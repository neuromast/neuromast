"""The local stack behind `neuromast serve`: the gateway core on one thread, behind the MCP seam.

Simulated only: nothing here has run against a real board. `open_sim` starts the authority
service and nm-sim as child processes, so no device key enters this process; the driver host
holds the link key alone. This module imports no key derivation; the owner's pairing step is
`neuromast.owner`, run as its own process.
"""

import contextlib
import hashlib
import heapq
import hmac
import itertools
import json
import os
import select
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from importlib.resources import files
from pathlib import Path
from typing import IO, Any, TypeVar, cast, get_args

import anyio
import anyio.to_thread

from neuromast.contract.frame import FrameError, parse_frame
from neuromast.contract.messages import Error, MessageError, Notification, Request, Result, decode
from neuromast.gateway import AuthorityClient, ChildProcess, DriverHost, Journal, SerialSession
from neuromast.gateway import Gateway as Core
from neuromast.gateway.admission import UnixSocket
from neuromast.gateway.driver_host import PinConnection
from neuromast.gateway.executor import monotonic_ms
from neuromast.gateway.local_socket import interrupt_waits, wait_readable
from neuromast.gateway.times import Clock, parse_iso, system_clock
from neuromast.interpreter import module as python_module
from neuromast.mcp.seam import Delivery, GatewayError, JsonObject, NoteKind, NotePage, Scope
from neuromast.private_file import private_opener

T = TypeVar("T")
Opened = tuple[Core, Callable[[], None]]
"""A gateway core and the call that closes it and the processes behind it."""

AUTHORITY = "authority.db"
JOURNAL = "journal.db"
JOURNAL_KEY = "journal.key"
SIM_STATE = "sim.json"
INSTALLED = "installed.json"
TOKENS = "tokens.json"
READ_TOKEN = "read.token"
ACT_TOKEN = "act.token"
BUILD_TOKEN = "build.token"
SCOPES: frozenset[str] = frozenset(get_args(Scope))
SIM_WIRING = tuple(
    PinConnection(pin, signal, 3300, 3300)
    for pin, signal in (
        ("A0", "soil_raw"),
        ("D0", "button"),
        ("D1", "cover"),
        ("D2", "lamp"),
        ("D3", "glow"),
        ("D4", "oled"),
        ("D5", "dimmer"),
        ("D6", "stop"),
    )
)
"""Scripted pin assignments for the simulated plant."""


def default_home() -> Path:
    """Where the simulator's records live unless `--home` says otherwise."""
    return Path.home() / ".neuromast" / "sim"


def token_digest(token: str) -> str:
    """The SHA-256 a token table keeps instead of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def read_private(path: Path, limit: int = -1) -> str:
    """Read UTF-8 text from a private file, optionally limiting the character count."""
    with open(path, encoding="utf-8", opener=private_opener) as stream:
        return stream.read(limit)


def read_token(path: Path) -> str:
    """One nonempty token from a private file."""
    raw = read_private(path, 4097)
    token = raw.strip()
    if len(raw) > 4096 or len(token.splitlines()) != 1:
        raise ValueError("the token file must hold one nonempty token")
    return token


class StopFirst:
    """Raised while a stop waits for the gateway thread: other work stops waiting on nodes.

    A stop goes ahead of everything (DC-8, DC-26). The gateway runs on one thread, so a stop
    queued behind a stalled read would wait out that read's timeout; while this is raised, a
    wait for a reply gives up at once, the reply counts as lost, and the stop runs next.
    """

    def __init__(self) -> None:
        self.waiting = 0
        self.running = False

    def interrupting(self) -> bool:
        """Whether a wait on a node should give up now: a stop is queued and none is running."""
        return self.waiting > 0 and not self.running


class SimPipe:
    """nm-sim as a child process on pipes; a read waits for replies only while one is owed."""

    def __init__(
        self,
        state: Path,
        window: bool = False,
        reply_s: float = 5.0,
        fixtures: Sequence[str] = (),
        interrupt: Callable[[], bool] = lambda: False,
    ) -> None:
        """`fixtures` are nm-sim's own options, such as `--soil open`."""
        self.command = python_module("neuromast.sim.cli", "--state", str(state), *fixtures)
        self.process = self._start(window)
        self.reply_s = reply_s
        self.interrupt = interrupt
        self._reply_id: int | str | None = None
        self._pending = b""
        self._ended = False

    def _start(self, window: bool = False) -> subprocess.Popen[bytes]:
        command = [*self.command, "--window"] if window else self.command
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def reopen(self) -> "SimPipe":
        """Replace a dead loopback child using its persistent pairing and stop latches."""
        if self._ended or self.process.poll() is not None:
            self.close()
            self.process = self._start()
            self._reply_id, self._pending, self._ended = None, b"", False
        return self

    def write(self, data: bytes) -> None:
        """Send one RPC request frame to the node."""
        message = decode(parse_frame(data).body)
        if not isinstance(message, Request):
            raise ValueError("simulator expects an RPC request")
        stdin = cast(IO[bytes], self.process.stdin)
        try:
            stdin.write(data)
            stdin.flush()
        except BrokenPipeError:
            self._ended = True
            raise
        self._reply_id = message.id

    def read(self) -> bytes:
        """Return notices and the current reply, abandoning the reply if a stop queues."""
        stdout = cast(IO[bytes], self.process.stdout)
        out: list[bytes] = []
        deadline = time.monotonic() + self.reply_s
        while wait_readable(
            lambda wait: bool(select.select([stdout], [], [], wait)[0]),
            deadline if self._reply_id is not None else 0.0,
            self.interrupt,
        ):
            chunk = os.read(stdout.fileno(), 65536)
            if not chunk:
                self._ended = True
                raise ConnectionError(
                    "simulated node closed its output. Check sim.json or choose a fresh --home"
                )
            *lines, self._pending = (self._pending + chunk).split(b"\n")
            for line in lines:
                try:
                    message = decode(parse_frame(line).body)
                except (FrameError, MessageError):
                    continue
                if isinstance(message, Notification):
                    out.append(line)
                elif (
                    isinstance(message, Result | Error)
                    and self._reply_id is not None
                    and message.id == self._reply_id
                ):
                    out.append(line)
                    self._reply_id = None
            if self._reply_id is not None and time.monotonic() >= deadline:
                break
        self._reply_id = None
        return b"".join(line + b"\n" for line in out)

    def close(self) -> None:
        """Close the node's input, so it ends, and wait for it."""
        with contextlib.suppress(BrokenPipeError):
            cast(IO[bytes], self.process.stdin).close()
        try:
            self.process.wait(timeout=self.reply_s)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        cast(IO[bytes], self.process.stdout).close()


def _state_error(name: str) -> ValueError:
    return ValueError(
        f"missing or invalid {name}. Restore the original simulator home or choose a fresh --home"
    )


def _record(path: Path, *, private: bool = False) -> dict[str, Any]:
    """Do not display simulator state, or start a new process for a damaged record."""
    try:
        with open(path, "rb", opener=private_opener if private else None) as stream:
            raw = stream.read(131073)
        if len(raw) <= 131072:
            parsed: object = json.loads(raw)
            if isinstance(parsed, dict):
                return cast(dict[str, Any], parsed)
    except (FileNotFoundError, ValueError, RecursionError):
        pass
    raise _state_error(path.name)


def open_sim(
    home: Path,
    clock: Clock = system_clock,
    fixtures: Sequence[str] = (),
    stop_first: StopFirst | None = None,
    *,
    authority_socket: UnixSocket | None = None,
) -> Opened:
    """The gateway over the simulator the owner paired in `home`, with its authority service.

    `fixtures` are nm-sim's own options, such as `--soil open`."""
    try:
        key = bytes.fromhex(read_private(home / JOURNAL_KEY, 68).strip())
        if len(key) != 32:
            raise ValueError
    except ValueError:
        raise _state_error(JOURNAL_KEY) from None
    if not (home / SIM_STATE).is_file():
        raise _state_error(SIM_STATE)
    installed = _record(home / INSTALLED)
    if not isinstance(installed.get("id"), str) or not installed["id"]:
        raise _state_error(INSTALLED)
    with contextlib.ExitStack() as stack:
        authority = authority_socket
        if authority is None:
            child = ChildProcess(home / AUTHORITY)
            stack.callback(child.close)
            authority = child
        client = AuthorityClient(authority)
        interrupt = stop_first.interrupting if stop_first else lambda: False
        port = SimPipe(home / SIM_STATE, fixtures=fixtures, interrupt=interrupt)
        stack.callback(port.close)
        session = SerialSession(
            port, installed["id"], client.link_key(installed["id"]), reopen=port.reopen
        )
        hello_at = clock()
        session.hello()
        drivers = DriverHost(clock)
        link = drivers.attach(installed, session, simulated=True, hello_at=hello_at)
        link.wiring = SIM_WIRING
        journal = Journal(home / JOURNAL, key, clock)
        stack.callback(journal.close)
        core = Core(journal, drivers, client, clock)
        core.tick()  # the first reads, so the first snapshot has facts
        close = stack.pop_all().close
    return core, close


class Local:
    """The MCP seam over one gateway core; every core call runs on the one thread that opened it.

    `tokens` maps each token's digest to its principal. Work waits in one queue, in order,
    except a stop, which goes ahead of all of it and cuts short any wait on a node (DC-8).
    `monotonic` must be the clock the core's executor uses for request deadlines.
    """

    act_scopes: frozenset[Scope] = frozenset()
    """On the simulator, the scopes its act grant holds, so a scope refusal can say to serve
    with `--act`; empty for any other gateway."""

    def __init__(
        self,
        opener: Callable[[], Opened],
        tokens: Mapping[str, str],
        clock: Clock = system_clock,
        stop_first: StopFirst | None = None,
        monotonic: Clock = monotonic_ms,
    ) -> None:
        self._thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nm-gateway")
        try:
            self.core, self._close = self._thread.submit(opener).result()
        except BaseException:
            self._thread.shutdown()
            raise
        self.tokens = dict(tokens)
        self.clock = clock
        self.monotonic = monotonic
        self.stop_first = stop_first or StopFirst()
        self._queue: list[tuple[int, int, bool, Callable[[Core], Any], Future[Any]]] = []
        self._lock = threading.Lock()
        self._order = itertools.count()

    @classmethod
    def sim(
        cls,
        home: Path,
        fixtures: Sequence[str] = (),
        *,
        authority_socket: UnixSocket | None = None,
    ) -> "Local":
        """The stack over the simulator in `home`, with the owner's token table and routes."""
        tokens = _record(home / TOKENS, private=True)
        if not tokens or not all(isinstance(v, str) and v for v in tokens.values()):
            raise _state_error(TOKENS)
        stop_first = StopFirst()
        local = cls(
            lambda: open_sim(
                home,
                fixtures=fixtures,
                stop_first=stop_first,
                authority_socket=authority_socket,
            ),
            tokens,
            stop_first=stop_first,
        )
        act = json.loads(files("neuromast.sim").joinpath("grant.json").read_text(encoding="utf-8"))
        local.act_scopes = frozenset(cast(list[Scope], act["scopes"]))
        return local

    async def call(self, work: Callable[[Core], T], *, stop: bool = False) -> T:
        """Run `work` on the gateway thread and wait for it; a stop goes ahead of the queue."""
        future: Future[T] = Future()
        with self._lock:
            if stop:
                self.stop_first.waiting += 1
            heapq.heappush(self._queue, (0 if stop else 1, next(self._order), stop, work, future))
        self._thread.submit(self._next)
        return await anyio.to_thread.run_sync(future.result)

    def _next(self) -> None:
        """On the gateway thread: run the first item in the queue, a stop before anything."""
        with self._lock:
            _, _, stop, work, future = heapq.heappop(self._queue)
            if stop:
                self.stop_first.waiting -= 1
                self.stop_first.running = True
        try:
            with interrupt_waits(self.stop_first.interrupting):
                future.set_result(work(self.core))
        except BaseException as error:  # handed to the caller, as ThreadPoolExecutor would
            future.set_exception(error)
        finally:
            if stop:
                self.stop_first.running = False

    def close(self) -> None:
        """Close the core and stop its processes, on its own thread."""
        self._thread.submit(self._close).result()
        self._thread.shutdown()

    async def run(self, every_s: float = 1.0) -> None:
        """The gateway's loop: reads due, events, rules and notes, every `every_s` seconds."""
        while True:
            await self.call(lambda core: core.tick())
            await anyio.sleep(every_s)

    async def _ask(
        self, work: Callable[[Core], Mapping[str, object]], stop: bool = False
    ) -> JsonObject:
        try:
            return cast(JsonObject, await self.call(work, stop=stop))
        except (OSError, ValueError) as error:  # ScopeError is a PermissionError
            raise GatewayError(str(error) or type(error).__name__) from None

    async def authenticate(self, token: str) -> str | None:
        """The principal a token names in the owner's table."""
        presented = token_digest(token)
        found = [p for d, p in self.tokens.items() if hmac.compare_digest(d, presented)]
        return found[0] if found else None

    async def scopes(self, principal: str) -> frozenset[Scope]:
        """The principal's live scopes; a value this build does not know is dropped."""
        held = await self.call(lambda core: core.scopes(principal))
        return frozenset(s for s in held if s in SCOPES)

    async def describe(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_describe`."""
        return await self._ask(lambda core: core.describe(principal, args))

    async def observe(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_observe`."""
        return await self._ask(lambda core: core.observe(principal, args))

    async def evidence(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_evidence`."""
        return await self._ask(lambda core: core.evidence(principal, args))

    async def objective(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_objective`."""
        return await self._ask(lambda core: core.objective(principal, args))

    def deadline(self, args: JsonObject) -> int | None:
        """A request's deadline as it arrives: now plus `expires_ms`, on the executor's clock."""
        expires = args.get("expires_ms")
        return self.monotonic() + expires if type(expires) is int else None

    async def request(
        self, principal: str, args: JsonObject, deadline_ms: int | None = None
    ) -> JsonObject:
        """`nm_request`, through the gateway's one executor.

        The deadline is the one the MCP server took as the call arrived, or is taken here, so
        time spent waiting for a scope lookup or the gateway thread counts against its
        `expires_ms`; a stop goes ahead of the queue.
        """
        deadline = self.deadline(args) if deadline_ms is None else deadline_ms
        stop = args.get("action") == "stop"
        return await self._ask(lambda core: core.request(principal, args, deadline), stop)

    async def routine(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_routine`."""
        return await self._ask(lambda core: core.routine(principal, args))

    async def setup(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_setup`."""
        return await self._ask(lambda core: core.setup(principal, args))

    async def artifact(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_artifact`."""
        return await self._ask(lambda core: core.artifact(principal, args))

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        """The poll route; a note older than `max_age_ms` is skipped."""
        wanted = sorted(kinds)

        def page(core: Core) -> Mapping[str, Any]:
            return core.notes(principal, cursor, wanted, objective, limit)

        try:
            found = await self.call(page)
        except (OSError, ValueError) as error:
            raise GatewayError(str(error) or type(error).__name__) from None
        now = self.clock()
        notes: list[JsonObject] = [
            n
            for n in found["notes"]
            if max_age_ms is None or now - parse_iso(n["at"]) <= max_age_ms
        ]
        return NotePage(notes, found["cursor"], truncated=found["gap"], more=found["more"])

    async def deliverable(
        self, principal: str, note: str, webhook_route: str | None = None
    ) -> bool:
        """Whether the note may be pushed to the principal now (SP-30)."""
        return await self.call(lambda core: core.deliverable(principal, note, webhook_route))

    async def webhook_route(self, principal: str, url: str) -> str | None:
        """The route the owner registered for this principal's webhook URL."""
        return await self.call(lambda core: core.webhook_route(principal, url))

    async def record_delivery(
        self,
        principal: str,
        note: str,
        delivery: str,
        route: str | None,
        outcome: Delivery,
        attempt: int,
    ) -> None:
        """Journal one delivery attempt."""
        await self.call(lambda core: core.record_delivery(note, delivery, attempt, outcome))
