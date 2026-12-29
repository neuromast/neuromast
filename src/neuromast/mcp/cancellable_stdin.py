"""Allow orderly shutdown while an MCP client keeps its input pipe open."""

import os
import stat
import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from threading import Lock
from typing import IO

import anyio

_active = Lock()


def _streaming() -> bool:
    """Only interpose on a native POSIX pipe or socket. Keep regular-file EOF semantics."""
    if os.name != "posix":
        return False
    try:
        if sys.stdin.buffer.fileno() != 0:
            return False
        # Never allocate our private pipe over a closed standard descriptor.
        os.fstat(1)
        os.fstat(2)
        mode = os.fstat(0).st_mode
        return stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)
    except (AttributeError, OSError, ValueError):
        return False


async def _relay(source: int, sink: IO[bytes], stop: anyio.CancelScope) -> None:
    # The SDK retains ownership of framing, including partial UTF-8 and CRLF.
    # Backpressure limits this relay to one small chunk at a time.
    destination = sink.fileno()
    try:
        with stop:
            while True:
                await anyio.wait_readable(source)
                try:
                    data = os.read(source, 8192)
                except BlockingIOError:
                    continue
                if not data:
                    return
                while data:
                    await anyio.wait_writable(destination)
                    try:
                        data = data[os.write(destination, data) :]
                    except BlockingIOError:
                        continue
    except (BrokenPipeError, ConnectionResetError):
        return
    finally:
        # Wake the SDK's blocking reader even on cancellation with a partial line.
        sink.close()


@asynccontextmanager
async def cancellable_stdin() -> AsyncGenerator[Callable[[], None]]:
    """Give the SDK a byte-for-byte input pipe that can be ended before its reader joins."""
    if not _streaming():
        yield lambda: None
        return
    if not _active.acquire(blocking=False):
        raise RuntimeError("another MCP transport is using stdin")
    try:
        inherited = os.get_inheritable(0)
        with os.fdopen(os.dup(0), "rb", buffering=0) as source:
            read_end, write_end = os.pipe()
            with os.fdopen(write_end, "wb", buffering=0) as sink:
                try:
                    os.set_blocking(write_end, False)
                    os.dup2(read_end, 0, inheritable=inherited)
                finally:
                    os.close(read_end)
                try:
                    async with anyio.create_task_group() as tasks:
                        stop = anyio.CancelScope()
                        tasks.start_soon(_relay, source.fileno(), sink, stop)
                        try:
                            yield stop.cancel
                        finally:
                            stop.cancel()
                finally:
                    os.dup2(source.fileno(), 0, inheritable=inherited)
    finally:
        _active.release()
