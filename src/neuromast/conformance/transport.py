"""Bounded exchanges over a POSIX serial port, a child process or the plant simulator."""

import fcntl
import json
import os
import select
import shlex
import stat
import subprocess
import termios
import time
import tty
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, cast

from neuromast.contract.canonical import Json
from neuromast.contract.frame import UNTAGGED, encode_frame, parse_frame
from neuromast.contract.keys import link_key, same_tag, thing_id
from neuromast.contract.messages import Error, Method, Notification, Request, Result, decode, encode
from neuromast.contract.tags import pair_proof
from neuromast.sim.port import SimPort

from .schema import valid

RX = 65536
TIMEOUT_S = 2.0


class Port(Protocol):
    def write(self, data: bytes) -> None: ...
    def readline(self, end: float) -> bytes: ...


@dataclass(frozen=True)
class Target:
    binding: Literal["sim", "serial", "stdio"]
    address: str = ""
    command: tuple[str, ...] = ()

    @classmethod
    def parse(cls, value: str) -> "Target":
        """Parse a simulator, a device beneath /dev, or a command with no shell expansion."""
        if value == "sim":
            return cls("sim")
        binding, _, address = value.partition(":")
        if binding == "serial" and Path(address).is_absolute() and address.startswith("/dev/"):
            return cls("serial", address)
        if binding == "stdio":
            try:
                command = tuple(shlex.split(address))
            except ValueError as error:
                raise ValueError(
                    f"the stdio target command could not be split: {error}. "
                    "Pass --target as stdio:command with balanced quotes, such as "
                    '--target "stdio:python -m neuromast.workers.camera --config camera.json"'
                ) from None
            if command:
                return cls("stdio", command=command)
        raise ValueError("target must be sim, serial:/dev/..., or stdio:command")


@dataclass
class _FdPort:
    source: int
    sink: int
    pending: bytearray = field(default_factory=bytearray)

    def write(self, data: bytes) -> None:
        end = time.monotonic() + TIMEOUT_S
        while data:
            if not select.select([], [self.sink], [], max(0, end - time.monotonic()))[1]:
                raise TimeoutError("target did not accept the request")
            try:
                data = data[os.write(self.sink, data) :]
            except BlockingIOError:
                continue

    def readline(self, end: float) -> bytes:
        while time.monotonic() < end:
            index = self.pending.find(b"\n")
            if index >= 0:
                line = bytes(self.pending[: index + 1])
                del self.pending[: index + 1]
                return line
            if len(self.pending) >= RX:
                raise ValueError("target exceeded the receive limit")
            ready, _, _ = select.select([self.source], [], [], max(0, end - time.monotonic()))
            if not ready:
                break
            try:
                chunk = os.read(self.source, RX - len(self.pending))
            except BlockingIOError:
                continue
            if not chunk:
                raise EOFError("target closed its output")
            self.pending.extend(chunk)
        raise TimeoutError("target did not reply")


@dataclass
class SimLinePort:
    sim: SimPort
    pending: list[bytes] = field(default_factory=list[bytes])

    def write(self, data: bytes) -> None:
        self.sim.write(data)
        self.pending.extend(self.sim.read().splitlines(keepends=True))

    def readline(self, end: float) -> bytes:
        if not self.pending:
            raise TimeoutError("simulator did not reply")
        return self.pending.pop(0)


@contextmanager
def open_serial(address: str) -> Generator[int]:
    """Own one POSIX terminal exclusively and put it into raw mode."""
    fd = os.open(address, os.O_NOCTTY | os.O_NONBLOCK | os.O_RDWR)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode) or not os.isatty(fd):
            raise ValueError("serial target must be a terminal character device")
        fcntl.ioctl(fd, termios.TIOCEXCL)
        previous = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            yield fd
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, previous)
            finally:
                fcntl.ioctl(fd, termios.TIOCNXCL)
    finally:
        os.close(fd)


@contextmanager
def open_target(target: Target) -> Generator[Port]:
    """Open the chosen transport for one local, bounded diagnostic session."""
    if target.binding == "sim":
        yield SimLinePort(SimPort())
    elif target.binding == "serial":
        with open_serial(target.address) as fd:
            yield _FdPort(fd, fd)
    else:
        with subprocess.Popen(
            target.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as process:
            assert process.stdin is not None and process.stdout is not None
            source, sink = process.stdout.fileno(), process.stdin.fileno()
            os.set_blocking(source, False)
            os.set_blocking(sink, False)
            try:
                yield _FdPort(source, sink)
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@dataclass
class Exchange:
    port: Port
    serial: bool
    sent: int = 0
    received: int = 0
    next_id: int = 0
    peer_rx: int = RX
    outbound: bytes | None = None
    inbound: bytes | None = None

    def request(
        self,
        method: Method,
        params: Mapping[str, Json],
        definition: str,
        *,
        link: bytes | None = None,
    ) -> Mapping[str, Json]:
        """Send one validated request and return its matching result."""
        self.next_id += 1
        envelope = "message.schema.json" if self.serial else "message-stdio.schema.json"
        body = encode(Request(self.next_id, method, params))
        if not valid(json.loads(body), envelope):
            raise ValueError(f"{method} request failed schema validation")
        if self.outbound is not None:
            self.sent += 1
        line = encode_frame(link or self.outbound, self.sent, body) if self.serial else body + b"\n"
        if len(line) > self.peer_rx:
            raise ValueError("request exceeds the target's advertised receive limit")
        self.port.write(line)
        end = time.monotonic() + TIMEOUT_S
        while time.monotonic() < end:
            reply = self.port.readline(end)
            if self.serial:
                frame = parse_frame(reply)
                if link is not None:
                    if frame.counter != 0 or not frame.verifies(link):
                        continue
                elif self.inbound is not None:
                    if not frame.verifies(self.inbound) or frame.counter <= self.received:
                        continue
                    self.received = frame.counter
                elif frame.tag != UNTAGGED:
                    continue
                reply = frame.body
            message = decode(reply)
            if not valid(json.loads(reply), envelope):
                raise ValueError(f"{method} reply failed message schema validation")
            if isinstance(message, Notification):
                continue
            if isinstance(message, Error) and message.id == self.next_id:
                refusal = message.refusal
                reason = refusal.reason if refusal else f"JSON-RPC error {message.code}"
                raise ValueError(f"{method} refused ({reason})")
            if isinstance(message, Result) and message.id == self.next_id:
                if not valid(message.result, "methods.schema.json", definition):
                    raise ValueError(f"{method} result failed schema validation")
                return message.result
        raise TimeoutError("target did not reply to the request ID")


def pair_simulated(exchange: Exchange, secret: bytes) -> str:
    """Pair only the simulated plant and verify its proof against its probe."""
    if not isinstance(exchange.port, SimLinePort):
        raise ValueError("pairing here requires the simulated plant")
    thing, link = thing_id(secret), link_key(secret)
    probe = exchange.request("describe", {}, "describe.probe_result")
    if probe["paired"] or not probe["window_ms"]:
        raise ValueError("the simulated plant has no open pairing window")
    reply = exchange.request(
        "pair", {"v": "nm05", "thing": thing, "s": secret.hex()}, "pair.result"
    )
    expected = pair_proof(
        link, thing, cast(str, probe["model"]), cast(str, probe["fw"]), cast(str, probe["manifest"])
    )
    if reply["thing"] != thing or not same_tag(cast(str, reply["proof"]), expected):
        raise ValueError("pairing proof did not match the probed simulator")
    return thing
