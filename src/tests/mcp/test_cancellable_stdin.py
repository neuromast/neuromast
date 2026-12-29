"""Run the fd-owning bridge in its own interpreter."""

import os
import subprocess
import sys

import pytest


@pytest.mark.skipif(os.name != "posix", reason="the bridge only applies to POSIX")
def test_partial_utf8_and_backpressure_preserve_bytes_order_eof_and_original_fd() -> None:
    # Deliberately split a UTF-8 code point across 8 KiB, fill the local pipe,
    # include CRLF, then end the input without a final newline.
    payload = b"x" * 8191 + ("☀\r\n" + "sample 9 ℃\n" * 40000 + "EOF").encode()
    script = """
import anyio, os, sys
from neuromast.mcp.cancellable_stdin import cancellable_stdin
async def echo():
    original = os.fstat(0)
    saved = os.dup(0)
    inherited = os.get_inheritable(0)
    # A duplicated descriptor shares its blocking mode. Anonymous pipe inode
    # numbers need not distinguish two different pipes on every POSIX host.
    assert os.get_blocking(saved)
    async with cancellable_stdin() as stop:
        os.set_blocking(saved, False)
        assert os.get_blocking(0)
        os.set_blocking(saved, True)
        await anyio.sleep(0.05)
        while True:
            await anyio.wait_readable(0)
            piece = os.read(0, 757)
            if not piece:
                break
            sys.stdout.buffer.write(piece)
        stop()
    assert os.fstat(0).st_ino == original.st_ino
    assert os.get_inheritable(0) == inherited
    os.set_blocking(saved, False)
    assert not os.get_blocking(0)
    os.set_blocking(saved, True)
    os.close(saved)
anyio.run(echo)
"""
    process = subprocess.run(
        [sys.executable, "-c", script],
        input=payload,
        stdout=subprocess.PIPE,
        timeout=20,
        check=True,
    )
    assert process.stdout == payload
