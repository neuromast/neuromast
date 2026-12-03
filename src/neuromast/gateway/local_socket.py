"""Local authority RPC, authenticated with the operating system's peer credentials."""

import ctypes
import json
import os
import select
import socket
import socketserver
import struct
import sys
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Protocol, cast

MAX_MESSAGE = 1024 * 1024
WAIT_SLICE_S = 0.02
_interrupt: ContextVar[Callable[[], bool] | None] = ContextVar("wait_interrupt", default=None)


class NotSent(InterruptedError):
    """An interrupted call that gave up before any byte of its request left."""


@contextmanager
def interrupt_waits(interrupt: Callable[[], bool]) -> Generator[None]:
    """Let device waits give up when the current gateway work is interrupted."""
    token = _interrupt.set(interrupt)
    try:
        yield
    finally:
        _interrupt.reset(token)


def wait_interrupted() -> bool:
    """Whether the current device wait should give up."""
    interrupt = _interrupt.get()
    return interrupt is not None and interrupt()


def wait_readable(
    ready: Callable[[float], bool],
    deadline: float,
    interrupt: Callable[[], bool] = wait_interrupted,
) -> bool:
    """Wait for readable input until the monotonic deadline or an interruption."""
    while not interrupt():
        left = max(0.0, deadline - time.monotonic())
        if ready(min(left, WAIT_SLICE_S)):
            return True
        if left <= WAIT_SLICE_S:
            break
    return False


def peer_uid(connection: socket.socket) -> int:
    """Read the UID the kernel assigned to the other end."""
    if sys.platform.startswith("linux"):
        size = struct.calcsize("3i")
        option = getattr(socket, "SO_PEERCRED", None)
        if not isinstance(option, int):
            raise OSError("SO_PEERCRED is unavailable")
        return int(struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, option, size))[1])
    if sys.platform == "darwin":
        getpeereid = ctypes.CDLL(None, use_errno=True).getpeereid
        getpeereid.argtypes = [
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]
        getpeereid.restype = ctypes.c_int
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        if getpeereid(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)) == 0:
            return uid.value
        raise OSError(ctypes.get_errno(), "getpeereid failed")
    raise OSError("Unix peer credentials are unavailable")


class LineReader(Protocol):
    def readline(self, size: int = -1, /) -> bytes: ...


def read_object(stream: LineReader) -> dict[str, Any]:
    """Read one bounded JSON object."""
    line: bytes = stream.readline(MAX_MESSAGE + 1)
    if len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
        raise ConnectionError("missing or oversized authority message")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("authority messages must be objects")
    return cast(dict[str, Any], value)


def require_peer(connection: socket.socket, uid: int) -> None:
    """Reject a peer that does not own the configured UID."""
    if peer_uid(connection) != uid:
        raise PermissionError("unexpected authority socket peer")


class SocketServer(socketserver.UnixStreamServer):
    """Accept requests only from the configured gateway UID."""

    def __init__(
        self, path: Path, uid: int, handle: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> None:
        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                try:
                    connection = cast(socket.socket, self.request)
                    require_peer(connection, uid)
                    connection.settimeout(2)
                    message = read_object(self.rfile)
                    # Each socket carries one request. Readability after it means the
                    # gateway closed its side or sent extra bytes instead of waiting.
                    with interrupt_waits(lambda: bool(select.select([connection], [], [], 0)[0])):
                        answer = handle(message)
                    self.wfile.write(json.dumps(answer).encode() + b"\n")
                except OSError:
                    return
                except (KeyError, TypeError, ValueError):
                    self.wfile.write(b'{"error":"invalid authority request"}\n')

        super().__init__(str(path), Handler)
        # Peer credentials enforce access even when the gateway has a different primary group.
        os.chmod(path, 0o666)
