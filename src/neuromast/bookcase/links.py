"""Discover and reconnect two known read-only nodes by paired identity over serial."""

import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from glob import glob
from typing import Any, Protocol, cast

from neuromast.conformance.transport import Exchange
from neuromast.contract.canonical import Json
from neuromast.contract.messages import Notification, Result
from neuromast.gateway.driver_host import DriverHost, Link, Port, SerialSession, StdioPort
from neuromast.gateway.records import errors
from neuromast.interpreter import module as python_module


class OwnedPort(Port, Protocol):
    def close(self) -> None: ...


@dataclass
class ProbePort:
    """Give the existing discovery exchange complete lines from the driver port."""

    port: Port
    pending: bytes = b""

    def write(self, data: bytes) -> None:
        self.port.write(data)

    def readline(self, end: float) -> bytes:
        while time.monotonic() < end:
            line, newline, rest = self.pending.partition(b"\n")
            if newline:
                self.pending = rest
                return line + newline
            chunk = self.port.read()
            if not chunk:
                break
            self.pending += chunk
        raise TimeoutError("no serial discovery reply")


def probe(port: ProbePort) -> Mapping[str, Json]:
    return Exchange(port, True).request("describe", {}, "describe.probe_result")


def open_worker(path: str) -> OwnedPort:
    """One process owns the terminal; the server keeps the link key in memory."""
    process = subprocess.Popen(
        python_module("neuromast.bookcase.serial_worker", path),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        umask=0o077,
    )
    return StdioPort(process, reply_s=1.0, framed=True)


def candidates(patterns: Sequence[str]) -> list[str]:
    """Enumerate owner-selected terminal paths, collapsing aliases to the same endpoint."""
    return sorted({os.path.realpath(path) for pattern in patterns for path in glob(pattern)})


@dataclass
class Offline:
    boot: str = "unavailable"
    tick: int = 0

    def call(self, method: str, params: Mapping[str, object]) -> None:
        raise ConnectionError("serial node is offline")

    def notices(self) -> list[Notification]:
        return []


class ReadSession(SerialSession):
    """Cover exactly the installed measured capabilities on a confirmed, read-only link."""

    def __init__(self, port: Port, thing: str, link: bytes, refs: Sequence[str]) -> None:
        super().__init__(port, thing, link)
        self.refs = set(refs)
        self.sample_seq = -1

    def call(self, method: str, params: Mapping[str, object]) -> Result:
        if method not in ("describe", "read", "health") or (
            method == "read" and set(params) != {"refs"}
        ):
            raise PermissionError("the bookcase link reads sensor refs only")
        reply = super().call(method, params)
        if not isinstance(reply, Result):
            raise ConnectionError(f"{self.thing} did not answer {method}")
        definition = "samples" if method == "read" else f"{method}.result"
        if errors(reply.result, "methods.schema.json", definition):
            raise ConnectionError(f"{self.thing} returned invalid {method} data")
        if method == "read" and self.sample_refs(reply.result) != set(
            cast(list[str], params["refs"])
        ):
            raise ConnectionError("read did not return exactly the requested measured refs")
        return reply

    def sample_refs(self, sample: Mapping[str, Json]) -> set[str]:
        if sample["boot"] != self.boot or "claims" in sample or "captures" in sample:
            return set()
        names = [
            item["n"]
            for section in ("pack", "unknown")
            for item in cast(Sequence[Mapping[str, str]], sample.get(section, ()))
        ]
        refs = set(names)
        return refs if len(names) == len(refs) and refs <= self.refs else set()

    def take_reports(self) -> list[Notification]:
        """Take authenticated reports already read, without touching the port."""
        pending, self._notices = self._notices, []
        return [notice for notice in pending if notice.method == "report"]

    def collect_reports(self) -> None:
        """Authenticate readable frames and leave reports queued for projection."""
        self._take()

    def notices(self) -> list[Notification]:
        self.collect_reports()
        return self.take_reports()


@dataclass
class Links:
    drivers: DriverHost
    descriptions: Mapping[str, dict[str, Any]]
    link_key: Callable[[str], bytes]
    discover: Callable[[], Sequence[str]]
    open_port: Callable[[str], OwnedPort] = open_worker
    simulated: bool = False
    connected: dict[str, tuple[str, OwnedPort]] = field(
        default_factory=dict[str, tuple[str, OwnedPort]]
    )

    def __post_init__(self) -> None:
        for thing in self.descriptions:
            self._offline(thing)

    def _offline(self, thing: str) -> None:
        self.drivers.links[thing] = Link(
            self.descriptions[thing],
            Offline(),
            self.simulated,
            self.drivers.clock(),
            health="offline",
        )

    def refresh(self, on_loss: Callable[[str], None]) -> None:
        """Handle loss on old terminals before closing them and authenticating new ones."""
        paths = set(self.discover())
        for thing, (path, _) in list(self.connected.items()):
            if path not in paths:
                on_loss(thing)
                self.drop(thing)
        occupied = {path for path, _ in self.connected.values()}
        for path in sorted(paths - occupied):
            if len(self.connected) == len(self.descriptions):
                break
            try:
                self._connect(path)
            except (OSError, ValueError):
                continue

    def _connect(self, path: str) -> None:
        port = self.open_port(path)
        keep = False
        try:
            candidate = probe(ProbePort(port))
            thing = str(candidate.get("thing", ""))
            if thing not in self.descriptions or thing in self.connected:
                return
            description = self.descriptions[thing]
            site = description["nm:site"]
            session = ReadSession(
                port, thing, self.link_key(thing), list(description["properties"])
            )
            hello_at = self.drivers.clock()
            try:
                session.hello()
            except (KeyError, TypeError) as error:
                raise ConnectionError("invalid serial hello") from error
            reply = session.call("describe", {})
            result = reply.result
            if (
                result.get("model") != description["version"]["model"]
                or result.get("fw") != site["fw"]
                or result.get("manifest") != site["manifest"]
                or sorted(cast(list[str], result["refs"])) != sorted(description["properties"])
            ):
                return
            # Discovery drains and replaces this session on loss, including rechecking identity.
            link = self.drivers.attach(
                description, session, self.simulated, auto_reconnect=False, hello_at=hello_at
            )
            if link.health != "ok":
                self._offline(thing)
                return
            link.description["nm:site"] = site | {"locator": path}
            self.connected[thing] = path, port
            keep = True
        finally:
            if not keep:
                port.close()

    def drop(self, thing: str) -> None:
        """Close the old port and leave the installed identity visible as offline."""
        _, port = self.connected.pop(thing)
        port.close()
        self._offline(thing)

    def close(self) -> None:
        for thing in list(self.connected):
            self.drop(thing)
