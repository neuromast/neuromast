"""Small, time- and output-bounded local device exchanges. No shell interpolation."""

import os
import selectors
import signal
import subprocess
import time
from contextlib import suppress

from neuromast.contract.canonical import canonical_json, digest

from .schema import Adapter, Obj, Scalar, decode


def exchange(argv: list[str], payload: bytes, *, timeout: int) -> bytes:
    end = time.monotonic() + timeout
    with (
        subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
        ) as process,
        selectors.DefaultSelector() as streams,
    ):
        assert process.stdin and process.stdout
        streams.register(process.stdout, selectors.EVENT_READ)
        if payload:
            streams.register(process.stdin, selectors.EVENT_WRITE)
        else:
            process.stdin.close()
        reply = bytearray()
        try:
            while streams.get_map():
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("worker timed out")
                for key, _ in streams.select(remaining):
                    if key.fileobj is process.stdin:
                        payload = payload[os.write(key.fd, payload[:512]) :]
                        if not payload:
                            streams.unregister(process.stdin)
                            process.stdin.close()
                    else:
                        chunk = os.read(key.fd, 8192)
                        if not chunk:
                            streams.unregister(process.stdout)
                        reply.extend(chunk)
                        if len(reply) > 131072:
                            raise ValueError("worker response too large")
            if process.wait(timeout=max(0, end - time.monotonic())):
                raise ValueError("worker failed")
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("worker timed out") from error
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    return bytes(reply)


def check_adapter(adapter: Adapter) -> None:
    if not os.access(adapter.executable, os.X_OK) or not os.path.isfile(adapter.executable):
        raise ValueError("an executable adapter file is required")
    with open(adapter.executable, "rb") as file:
        source = file.read(16 * 1024 * 1024 + 1)
    if len(source) > 16 * 1024 * 1024 or digest(source) != adapter.digest:
        raise ValueError("adapter digest mismatch or size above 16 MiB")


def invoke(adapter: Adapter, inputs: Obj) -> Scalar:
    check_adapter(adapter)
    request = canonical_json({"version": 1, "inputs": inputs}) + b"\n"
    reply = decode(exchange([adapter.executable], request, timeout=adapter.timeout_s))
    if reply.keys() != {"value"}:
        raise ValueError("unexpected adapter output")
    return checked_value(adapter, reply["value"])


def checked_value(adapter: Adapter, value: object) -> Scalar:
    """Use exactly the registered scalar type for live samples and scripted inputs."""
    if (
        adapter.output == "number"
        and isinstance(value, int | float)
        and not isinstance(value, bool)
        and -1e12 <= value <= 1e12
    ):
        return float(value)
    if adapter.output == "text" and isinstance(value, str) and 1 <= len(value) <= 512:
        return value
    if adapter.output == "boolean" and type(value) is bool:
        return value
    raise ValueError("unexpected adapter output")
