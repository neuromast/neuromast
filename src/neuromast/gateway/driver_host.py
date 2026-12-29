"""The driver host: links to nodes with the link key only, and launches `stdio` services.

It relays `challenge`, `write` and `renew` and never sees a pairing secret or an authority key.
"""

import contextlib
import json
import os
import pwd
import selectors
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from ..adapters.config import DELEGATED_CONFIG, DELEGATED_STATE
from ..contract.canonical import Json, canonical_json, digest
from ..contract.frame import FrameError, encode_frame, parse_frame
from ..contract.keys import SessionKeys, session_keys
from ..contract.messages import (
    Error,
    Message,
    MessageError,
    Notification,
    Request,
    Result,
    decode,
    encode,
)
from ..contract.ticks import diff
from .inventory import served_route
from .local_socket import wait_interrupted, wait_readable
from .records import errors
from .times import Clock, monotonic_clock

RX = 8192
RETRY_MIN_MS = 250
RETRY_MAX_MS = 5000
REANCHOR_MS = 2**30
"""A sample or health read further than this past the clock anchor moves the anchor to it."""


class Port(Protocol):
    """A byte stream to one node: a serial port, `nm-sim`'s `SimPort`, or a child's pipes."""

    def write(self, data: bytes) -> None:
        """Send bytes to the node."""
        ...

    def read(self) -> bytes:
        """Return every byte the node has sent so far."""
        ...


Reply = Result | Error | None
"""A reply; `None` is a lost one, which leaves the outcome unknown (DC-26)."""


class Session(Protocol):
    """One node's request and reply link, on any binding."""

    boot: str
    tick: int

    def call(self, method: str, params: Mapping[str, object]) -> Reply:
        """Send one request and return its reply, or `None` if none came."""
        ...

    def notices(self) -> list[Notification]:
        """Take the reports and events the node sent unasked."""
        ...


class SerialSession:
    """A node on `serial`, `tcp` or `mqtt` lines: hello, frame tags, counters and request ids."""

    def __init__(
        self,
        port: Port,
        thing: str,
        link: bytes,
        rand: Callable[[int], bytes] = os.urandom,
        *,
        reopen: Callable[[], Port] | None = None,
    ) -> None:
        self.port = port
        self.thing = thing
        self.link = link
        self.rand = rand
        self.reopen = reopen
        self.keys: SessionKeys | None = None
        self.sent = self.received = self.ids = 0
        self.boot = ""
        self.tick = 0
        self._buffer = b""
        self._notices: list[Notification] = []

    def hello(self) -> Mapping[str, Json]:
        """Start a session under the link key; it is confirmed by the next request (DC-23)."""
        self._buffer = b""
        self._notices.clear()
        ng = self.rand(16).hex()
        params = {"v": "nm05", "thing": self.thing, "ng": ng, "rx": RX}
        reply = self._exchange("hello", params, counter=0)
        if not isinstance(reply, Result):
            raise ConnectionError(f"{self.thing} did not answer hello")
        if reply.result.get("ng") != ng:
            raise ConnectionError(f"{self.thing} did not echo the current hello nonce")
        if errors(reply.result, "methods.schema.json", "hello.result"):
            raise ConnectionError(f"{self.thing} sent an invalid hello result")
        self.keys = session_keys(self.link, ng, str(reply.result["nd"]))
        self.sent = self.received = 0
        self.boot, self.tick = str(reply.result["boot"]), int(cast(int, reply.result["tick"]))
        return reply.result

    def reconnect(self) -> Result:
        """Restore the byte stream if needed and confirm new keys with a health read."""
        boot, tick = self.boot, self.tick
        try:
            if self.reopen is not None:
                self.port = self.reopen()
            self.hello()
            health = self.call("health", {})
            if (
                not isinstance(health, Result)
                or health.result.get("boot") != self.boot
                or errors(health.result, "methods.schema.json", "health.result")
            ):
                raise ConnectionError(f"{self.thing} did not confirm its new session")
        except OSError:
            self.keys = None
            self.boot, self.tick = boot, tick
            self._notices.clear()
            raise
        return health

    def call(self, method: str, params: Mapping[str, object]) -> Reply:
        """Send one request under the session key and return its reply."""
        if self.keys is None:
            raise ConnectionError("no session: call hello first")
        self.sent += 1
        return self._exchange(method, params, counter=self.sent)

    def notices(self) -> list[Notification]:
        """Collect what the node sent unasked, tags and counters checked."""
        self._take()
        found, self._notices = self._notices, []
        return found

    def _exchange(self, method: str, params: Mapping[str, object], counter: int) -> Reply:
        self.ids += 1
        request = Request(self.ids, cast(Any, method), cast(Mapping[str, Json], params))
        key = self.link if counter == 0 else cast(SessionKeys, self.keys).g2d
        self.port.write(encode_frame(key, counter, encode(request)))
        for _ in range(2):  # the reply, or the reply after the node's queued events
            for message in self._take(hello=counter == 0):
                if isinstance(message, Result | Error) and message.id == self.ids:
                    return message
        return None

    def _take(self, hello: bool = False) -> list[Message]:
        """Parse whole lines; drop any that fails its tag or does not raise the counter (DC-3)."""
        self._buffer += self.port.read()
        *lines, self._buffer = self._buffer.split(b"\n")
        taken: list[Message] = []
        for line in lines:
            try:
                frame = parse_frame(line)
                message = decode(frame.body)
            except (FrameError, MessageError):
                continue
            if hello and frame.counter == 0 and frame.verifies(self.link):
                taken.append(message)
            elif (
                not hello
                and self.keys
                and frame.counter > self.received
                and frame.verifies(self.keys.d2g)
            ):
                self.received = frame.counter
                if isinstance(message, Notification):
                    self._notices.append(message)
                else:
                    taken.append(message)
        return taken


class StdioSession:
    """A service or adapter on `stdio`: one JSON-RPC object per line, its account the boundary."""

    def __init__(self, port: Port) -> None:
        self.port = port
        self.ids = 0
        self.boot = ""
        self.tick = 0
        self._buffer = b""
        self._notices: list[Notification] = []

    def hello(self, thing: str) -> Mapping[str, Json]:
        """The first exchange, with no nonces."""
        reply = self.call("hello", {"v": "nm05", "thing": thing, "rx": RX})
        if not isinstance(reply, Result):
            raise ConnectionError(f"{thing} did not answer hello")
        self.boot, self.tick = str(reply.result["boot"]), int(cast(int, reply.result["tick"]))
        return reply.result

    def call(self, method: str, params: Mapping[str, object]) -> Reply:
        """Send one request line and return its reply."""
        if method != "stop" and wait_interrupted():
            return None
        self.ids += 1
        request = Request(self.ids, cast(Any, method), cast(Mapping[str, Json], params))
        self.port.write(encode(request) + b"\n")
        for message in self._take():
            if isinstance(message, Result | Error) and message.id == self.ids:
                return message
        return None

    def notices(self) -> list[Notification]:
        """Collect what the service sent unasked."""
        self._take()
        found, self._notices = self._notices, []
        return found

    def _take(self) -> list[Message]:
        self._buffer += self.port.read()
        *lines, self._buffer = self._buffer.split(b"\n")
        taken: list[Message] = []
        for line in lines:
            try:
                message = decode(line)
            except MessageError:
                continue
            if isinstance(message, Notification):
                self._notices.append(message)
            else:
                taken.append(message)
        return taken


@dataclass(frozen=True)
class PinConnection:
    """An owner-supplied point-to-point connection from a commissioning wiring sheet."""

    pin: str
    signal: str
    signal_mv: int
    pin_max_mv: int


@dataclass
class Link:
    """One installed thing as the driver host holds it."""

    description: dict[str, Any]
    session: Session
    simulated: bool
    wall_at_hello: int
    rev: int = 0
    latched: list[str] = field(default_factory=list[str])
    inhibited: list[str] = field(default_factory=list[str])
    health: Literal["ok", "degraded", "offline"] = "ok"
    wiring: tuple[PinConnection, ...] = ()
    retry_at: int | None = None
    retry_ms: int = 0
    auto_reconnect: bool = True
    lost: bool = False
    loss_pending: bool = False
    fresh_after_ms: int | None = None
    # The route in the description as installed, kept if the link later advertises another.
    installed_route: str | None = None
    # The device clock may run ahead. Only adjust sample times, never lease deadlines.
    sample_offset_ms: int = 0


class DriverHost:
    """The links to every installed thing, and the node clock mapped to wall time."""

    def __init__(self, clock: Clock, monotonic: Clock = monotonic_clock) -> None:
        self.clock = clock
        self.monotonic = monotonic
        self.links: dict[str, Link] = {}
        # Discovery supplied by the local host. Neither a locator nor a probe grants access.
        self.discovery: dict[tuple[str, str], Mapping[str, object]] = {}
        self._reconnected: set[str] = set()
        self.on_loss: Callable[[Link], bool] | None = None

    def attach(
        self,
        description: Mapping[str, Any],
        session: Session,
        simulated: bool,
        *,
        auto_reconnect: bool = True,
        hello_at: int | None = None,
    ) -> Link:
        """Install a thing whose session has said hello, and read its health.

        Map the node's hello tick to the start of the handshake, as on
        reconnect. Using its completion can put every sample in the future
        by the time it took to deliver the reply. The reconnect boundary
        itself still uses the completion time.

        A route with external link management drains its old reports and projects its
        own gaps before replacing a link.
        """
        attached_at = self.clock()
        link = Link(
            dict(description),
            session,
            simulated,
            attached_at if hello_at is None else hello_at,
            auto_reconnect=auto_reconnect,
        )
        link.installed_route = served_route(description)
        thing: str = description["id"]
        if thing in self.links and auto_reconnect:
            previous = self.links[thing]
            self._lost(previous, "offline")
            self._notify_loss(previous)
            link.loss_pending = previous.loss_pending
            link.fresh_after_ms = attached_at
            self._reconnected.add(thing)
        self.links[thing] = link
        self.health(thing)
        return link

    def call(self, thing: str, method: str, params: Mapping[str, object]) -> Reply:
        """Relay one request without replaying effects after link loss."""
        link = self.links[thing]
        if link.retry_ms and method != "stop":
            return None  # leave the stream idle until the next scheduled hello
        reply = self._call(link, method, params)
        if (
            method == "stop"
            and reply is None
            and link.retry_at is not None
            and self._reconnect(link)
        ):
            # A stop latches and voids admissions. It can run even during backoff or fencing.
            reply = self._call(link, method, params)
        # The stop and its immediate reconnect attempt both run before any journal write.
        self._notify_loss(link)
        return reply

    def _call(self, link: Link, method: str, params: Mapping[str, object]) -> Reply:
        try:
            reply = link.session.call(method, params)
        except OSError:
            self._lost(link, "offline")
            return None
        if reply is None:
            self._lost(link, "degraded")
        elif isinstance(reply, Result) and isinstance(reply.result.get("rev"), int):
            link.rev = cast(int, reply.result["rev"])
        return reply

    def _lost(self, link: Link, status: Literal["offline", "degraded"]) -> None:
        if wait_interrupted():
            return
        if not link.retry_ms:
            link.health = status
        if not link.lost:
            link.lost = True
            link.loss_pending = link.auto_reconnect
        if (
            link.auto_reconnect
            and isinstance(link.session, SerialSession)
            and link.retry_at is None
        ):
            link.retry_at = self.monotonic()

    def _notify_loss(self, link: Link) -> None:
        if link.loss_pending and self.on_loss is not None and self.on_loss(link):
            link.loss_pending = False

    def reconnect(self) -> set[str]:
        """Try due links once each, returning the installations with a confirmed session."""
        for link in self.links.values():
            self._notify_loss(link)
            if (
                link.retry_at is not None
                and self.monotonic() >= link.retry_at
                and not wait_interrupted()
            ):
                self._reconnect(link)
        reconnected, self._reconnected = self._reconnected, set()
        return reconnected

    def _reconnect(self, link: Link) -> bool:
        assert isinstance(link.session, SerialSession)
        at = self.clock()
        try:
            reply = link.session.reconnect()
        except OSError:
            if not wait_interrupted():
                link.health = "offline"
                link.retry_ms = min(RETRY_MAX_MS, max(RETRY_MIN_MS, 2 * link.retry_ms))
                link.retry_at = self.monotonic() + link.retry_ms
            return False
        link.wall_at_hello = at
        link.sample_offset_ms = 0
        link.fresh_after_ms = self.clock()
        link.rev = cast(int, reply.result["rev"])
        link.lost = False
        self._record_health(link, reply)
        link.retry_at, link.retry_ms = None, 0
        self._reconnected.add(link.session.thing)
        return True

    def health(self, thing: str) -> Reply:
        """Read `health`: boot, rev, stop latches and inhibitions."""
        reply = self.call(thing, "health", {})
        if isinstance(reply, Result):
            self._record_health(self.links[thing], reply)
        return reply

    def _record_health(self, link: Link, reply: Result) -> None:
        tick = reply.result.get("tick")
        if reply.result.get("boot") == link.session.boot and type(tick) is int:
            self._advance(link, tick)
        link.latched = [str(d) for d in cast(list[Json], reply.result.get("latched", []))]
        link.inhibited = [str(i) for i in cast(list[Json], reply.result.get("inhibited", []))]
        if not link.lost:
            link.health = "ok"

    def confirm_read(self, link: Link) -> bool:
        """Accept samples only on a live link, or after a same-session read confirms recovery."""
        if link.retry_at is not None or link.loss_pending:
            return False
        if link.lost:
            link.fresh_after_ms = self.clock()
            link.lost = False
        link.health = "ok"
        return True

    def poll(self) -> list[tuple[str, Notification]]:
        """Take every thing's reports and events, and track stop and revision changes."""
        found: list[tuple[str, Notification]] = []
        for thing, link in self.links.items():
            if link.retry_ms:
                continue
            try:
                notices = link.session.notices()
            except OSError:
                self._lost(link, "offline")
                self._notify_loss(link)
                continue
            for notice in notices:
                params = notice.params
                if isinstance(params.get("rev"), int):
                    link.rev = cast(int, params["rev"])
                if notice.method == "event" and params.get("kind") == "stop":
                    self.health(thing)
                found.append((thing, notice))
        return found

    def sample_ms(self, thing: str, tick: int, *, solicited: bool = False) -> int:
        """Map measured data and its expiry without ever moving them later.

        A reply sampled for a read cannot be taken after the reply arrives.
        Use that upper bound for a fast device. Apply the correction to all
        frames on this session, including delayed reports. Only a solicited
        read sets the bound. Reports, claims and deadlines cannot reset it.
        """
        link = self.links[thing]
        at = self.observed_ms(thing, tick)
        if solicited:
            link.sample_offset_ms = max(link.sample_offset_ms, at - self.clock())
        return at - link.sample_offset_ms

    def observed_ms(self, thing: str, tick: int) -> int:
        """Map a tick using the session anchor, including future lease deadlines."""
        link = self.links[thing]
        self._advance(link, tick)
        return link.wall_at_hello + diff(tick, link.session.tick)

    @staticmethod
    def _advance(link: Link, tick: int) -> None:
        """Move the anchor forward along the node's own ticks, so a session older than 2^31 ms
        still maps: `diff` is signed modulo 2^32. The mapping itself does not change, so no
        time stamped before or after moves, and a late frame before the anchor maps back."""
        ahead = diff(tick, link.session.tick)
        if ahead > REANCHOR_MS:
            link.wall_at_hello += ahead
            link.session.tick = tick


@dataclass(frozen=True)
class Launch:
    """How to start one `stdio` service: its command, `--config` file, secrets and account.

    `driver` is the digest of the `driver.json` catalogue entry, which DC-21 checks against
    the catalogue index before a write-capable driver is enabled.
    """

    thing: str
    entry: tuple[str, ...]
    config: dict[str, Any]
    secrets: dict[str, bytes]
    account: str | None
    driver: str


def launch_plan(
    driver: Mapping[str, Any],
    thing: str,
    values: Mapping[str, str | int | bool],
    secrets: Mapping[str, bytes],
    ops: Mapping[str, Sequence[str]],
    has_outputs: bool,
    account: str | None,
) -> Launch:
    """Check a `driver.json` and the owner's values, and plan the launch (section 8, DC-29)."""
    problems = errors(driver, "driver.schema.json")
    if problems or "entry" not in driver:
        raise ValueError(f"not a launchable driver: {problems or ['no entry']}")
    declared: dict[str, Any] = driver.get("config", {})
    wanted = {k for k, v in declared.items() if v["type"] == "secret"}
    if set(secrets) != wanted or set(values) != set(declared) - wanted:
        raise ValueError("config values and secrets must match driver.json's config exactly")
    config: dict[str, Any] = dict(values)
    config |= {name: {"secret_fd": 3 + i} for i, name in enumerate(sorted(secrets))}
    file: dict[str, Any] = {
        "thing": thing,
        "launched_by": "authority" if has_outputs else "driver_host",
        "config": config,
    }
    if ops:
        file["ops"] = {ref: list(names) for ref, names in ops.items()}
    problems = errors(file, "driver-config.schema.json")
    if problems:
        raise ValueError(f"bad config file: {problems}")
    entry_digest = digest(canonical_json(cast(Json, dict(driver))))
    return Launch(thing, tuple(driver["entry"]), file, dict(secrets), account, entry_digest)


class StdioPort:
    """A child process's pipes as a port; a read waits for a reply only while one is owed."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        reply_s: float = 5.0,
        config: Path | None = None,
        *,
        framed: bool = False,
    ) -> None:
        self.process = process
        self.reply_s = reply_s
        self.config = config
        self.framed = framed
        self._owed: int | str | None = None
        self._pending = b""
        self._selector = selectors.DefaultSelector()
        assert process.stdout is not None
        self._selector.register(process.stdout, selectors.EVENT_READ)

    def write(self, data: bytes) -> None:
        """Send bytes on the child's stdin."""
        assert self.process.stdin is not None
        self.process.stdin.write(data)
        self.process.stdin.flush()
        self._owed = json.loads(parse_frame(data).body if self.framed else data)["id"]

    def read(self) -> bytes:
        """Return what the child has written, waiting up to `reply_s` if a reply is owed."""
        assert self.process.stdout is not None
        out = b""
        deadline = time.monotonic() + self.reply_s
        while wait_readable(
            lambda wait: bool(self._selector.select(wait)),
            deadline if self._owed is not None else 0.0,
        ):
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                # Let the session authenticate the bytes already read before reporting loss.
                if self.framed and not out:
                    raise ConnectionError("serial worker closed its output")
                break
            out += chunk
            *complete, self._pending = (self._pending + chunk).split(b"\n")
            for line in complete:
                try:
                    message = decode(parse_frame(line).body if self.framed else line)
                except (FrameError, MessageError):
                    continue
                if isinstance(message, Result | Error) and message.id == self._owed:
                    self._owed = None
            if len(out) > 1024 * 1024 or len(self._pending) > RX:
                raise ConnectionError("stdio service exceeded its frame limit")
            if self._owed is not None and time.monotonic() >= deadline:
                break
        self._owed = None
        return out

    def close(self) -> None:
        """Close stdin, wait for the child to end, and close its stdout."""
        assert self.process.stdin is not None and self.process.stdout is not None
        with contextlib.suppress(BrokenPipeError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self._selector.close()
        self.process.stdout.close()
        if self.config is not None:
            self.config.unlink(missing_ok=True)


def start(
    plan: Launch,
    workdir: Path,
    launcher: Literal["driver_host", "authority"],
    *,
    delegate: bool = False,
) -> StdioPort:
    """Run `entry --config <file>`, passing each secret on an inherited, read-once descriptor."""
    if plan.config["launched_by"] != launcher:
        raise PermissionError(f"{plan.thing} is launched by the {plan.config['launched_by']}")
    identity = pwd.getpwnam(plan.account) if plan.account is not None else None
    if delegate:
        if launcher != "authority" or identity is None or not Path(plan.entry[0]).is_absolute():
            raise PermissionError(
                "delegation requires a dedicated adapter account and absolute entry"
            )
        workdir = workdir.resolve(strict=True)
        directory = workdir.stat()
        if (
            directory.st_uid != os.geteuid()
            or directory.st_gid != identity.pw_gid
            or directory.st_mode & 0o777 != 0o710
        ):
            raise PermissionError(
                "adapter workdir must be authority-owned and traversable only by its group"
            )
        try:
            state = (workdir / DELEGATED_STATE).lstat()
        except FileNotFoundError:
            raise PermissionError("adapter state directory is missing") from None
        if (
            not stat.S_ISDIR(state.st_mode)
            or state.st_uid != identity.pw_uid
            or stat.S_IMODE(state.st_mode) != 0o700
        ):
            raise PermissionError("adapter state directory must be adapter-owned with mode 0700")
    reads: list[int] = []
    path: Path | None = None
    try:
        for name in sorted(plan.secrets):
            data = plan.secrets[name]
            fd, writer = os.pipe()
            reads.append(fd)
            try:
                os.set_blocking(writer, False)
                if os.write(writer, data) != len(data):
                    raise ValueError("vendor secret exceeds pipe capacity")
            finally:
                os.close(writer)
        config = dict(plan.config["config"])
        config |= {
            name: {"secret_fd": fd} for name, fd in zip(sorted(plan.secrets), reads, strict=True)
        }
        body = plan.config | {"config": config}
        switch = identity
        command = list(plan.entry)
        if delegate:
            assert identity is not None
            # The administrator grants sudo for exactly this entry and config path as this UID.
            fixed = workdir / DELEGATED_CONFIG
            fd = os.open(fixed, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            path = fixed
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                if os.fstat(file.fileno()).st_gid != identity.pw_gid:
                    raise PermissionError("adapter config must inherit the adapter's group")
                json.dump(body, file)
                file.flush()
                os.fchmod(file.fileno(), 0o640)
            close_from = max(reads, default=2) + 1
            command = [
                "/usr/bin/sudo",
                "-n",
                "-C",
                str(close_from),
                "-u",
                f"#{identity.pw_uid}",
                "--",
                *command,
            ]
            switch = None
        else:
            with tempfile.NamedTemporaryFile(
                mode="w", dir=workdir, suffix=".config.json", delete=False
            ) as file:
                path = Path(file.name)
                json.dump(body, file)
                if identity is not None:
                    os.fchown(file.fileno(), identity.pw_uid, identity.pw_gid)
        process = subprocess.Popen(
            [*command, "--config", str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            pass_fds=reads,
            user=switch.pw_uid if switch else None,
            group=switch.pw_gid if switch else None,
            extra_groups=[] if switch else None,
            umask=0o077,
            env={"PATH": os.defpath},
            cwd="/" if delegate else None,
        )
    except (OSError, ValueError):
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    finally:
        for fd in reads:
            os.close(fd)
    return StdioPort(process, config=path)
