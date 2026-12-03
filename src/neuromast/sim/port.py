"""The simulated node's host side: its clock, its storage and the byte stream in front of it."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from neuromast.contract.frame import FrameError, parse_frame
from neuromast.contract.messages import Error, Message, MessageError, Request, Result, decode
from neuromast.node.core import Node

from .plant import FW, MANIFEST, Plant


class Clock:
    """A clock a test sets by hand: `ms` is milliseconds since the node booted."""

    def __init__(self, ms: int = 0) -> None:
        self.ms = ms

    def __call__(self) -> int:
        return self.ms

    def restart(self) -> None:
        """A reboot: the node's clock starts again."""
        self.ms = 0


class RealClock(Clock):
    """Elapsed time from the node's first clock read, plus its starting uptime `ms`."""

    def __init__(self, ms: int = 0) -> None:
        super().__init__(ms)
        self._booted: float | None = None

    def __call__(self) -> int:
        now = time.monotonic()
        if self._booted is None:
            self._booted = now
        return self.ms + int((now - self._booted) * 1000)

    def restart(self) -> None:
        super().restart()
        self._booted = None


class Store(Protocol):
    """What survives a reboot: the boot counter, `S` and the stop latches."""

    def load(self) -> dict[str, Any]: ...

    def save(self, kept: dict[str, Any]) -> None: ...


class Memory:
    """Storage that lasts as long as the process."""

    def __init__(self) -> None:
        self.kept: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.kept))

    def save(self, kept: dict[str, Any]) -> None:
        self.kept = json.loads(json.dumps(kept))


class FileStore:
    """Storage in a JSON file, so a simulated node stays paired between runs."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Any]:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def save(self, kept: dict[str, Any]) -> None:
        """Replace the file with one only its owner can read: it holds `S` in the clear."""
        staged = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(staged, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(json.dumps(kept))
        os.replace(staged, self.path)


class SimPort:
    """`nm-sim-plant` behind a serial-like stream, with its board, clock and storage in reach."""

    def __init__(
        self,
        clock: Clock | None = None,
        store: Store | None = None,
        rand: Callable[[int], bytes] = os.urandom,
        lose_reply: int = 0,
    ) -> None:
        self.plant = Plant()
        self.clock = clock or RealClock()
        self.store = store or Memory()
        self.rand = rand
        self.node = Node(MANIFEST, FW, self.plant, self.clock, self.store, self.rand)
        self.lose_reply = lose_reply
        """How many replies to drop, starting with the reply to the next `write`. Simulated."""
        self._losing = 0
        self._input: bytes | None = b""
        self._out = b""

    def reboot(self) -> None:
        """Cut the power: a new boot with the same storage; unsent bytes are lost."""
        self.clock.restart()
        self.node = Node(MANIFEST, FW, self.plant, self.clock, self.store, self.rand)
        self._input = b""
        self._out = b""

    def press_local_stop(self) -> None:
        """Press the simulated local stop and queue its authenticated report."""
        self._out += b"".join(self.node.local_stop("all", True))

    def write(self, data: bytes) -> None:
        """Send bytes to the node. A reply being lost is dropped, as on a cut line: the node
        still acts on the request, and its unasked events still arrive."""
        while data and (self.lose_reply or self._losing):
            cut = data.find(b"\n") + 1
            chunk = data[:cut] if cut else data
            data = data[len(chunk) :]
            if self._input is not None:
                self._input = (
                    self._input + chunk if len(self._input) + len(chunk) <= self.node.rx else None
                )
            request = _message(self._input) if cut and self._input is not None else None
            if cut:
                self._input = b""
            for line in self.node.feed(chunk):
                reply = _message(line)
                if isinstance(reply, Result | Error):
                    if (
                        self.lose_reply
                        and isinstance(request, Request)
                        and request.method == "write"
                        and reply.id == request.id
                    ):
                        self._losing, self.lose_reply = self.lose_reply, 0
                    if self._losing:
                        self._losing -= 1
                        continue
                self._out += line
        if data:
            self._out += b"".join(self.node.feed(data))

    def read(self) -> bytes:
        """Take every byte the node has sent, after letting its clock act."""
        out = self._out + b"".join(self.node.poll())
        self._out = b""
        return out


def _message(line: bytes) -> Message | None:
    """Read the RPC id in a whole frame. The node handles frame acceptance."""
    try:
        return decode(parse_frame(line).body)
    except (FrameError, MessageError):
        return None
