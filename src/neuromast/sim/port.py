"""The simulated node's host side: its clock, its storage and the byte stream in front of it."""

import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from neuromast.contract.frame import FrameError, parse_frame
from neuromast.contract.messages import Error, Message, MessageError, Request, Result, decode
from neuromast.node.core import Node
from neuromast.private_file import private_opener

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
        try:
            with open(self.path, "rb", opener=private_opener) as stream:
                raw = stream.read(8193)
        except FileNotFoundError:
            return {}
        try:
            if len(raw) <= 8192:
                record: object = json.loads(raw, object_pairs_hook=_unique)
                if isinstance(record, dict):
                    saved = cast(dict[str, Any], record)
                    if _valid_state(saved):
                        return saved
        except (ValueError, RecursionError):
            pass
        raise ValueError("invalid simulator state. Restore the original file or use a new --state")

    def save(self, kept: dict[str, Any]) -> None:
        """Publish one complete private record, preserving the last one on a failed write."""
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, delete=False
        ) as stream:
            staged = Path(stream.name)
            try:
                json.dump(kept, stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(staged, self.path)
            finally:
                staged.unlink(missing_ok=True)


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    state = dict(items)
    if len(state) != len(items):
        raise ValueError("duplicate field in simulator state")
    return state


def _valid_state(saved: dict[str, Any]) -> bool:
    boot, latches, secret = saved.get("boot"), saved.get("latched"), saved.get("s")
    return (
        saved.keys() == {"boot", "s", "latched"}
        and type(boot) is int
        and boot >= 0
        and isinstance(latches, list)
        and all(isinstance(key, str) and key for key in cast(list[object], latches))
        and (
            secret is None
            or (isinstance(secret, str) and re.fullmatch("[a-f0-9]{64}", secret) is not None)
        )
    )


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
