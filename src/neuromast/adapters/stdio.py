"""Serve nm05 requests on the launcher's inherited pipes."""

import base64
import os
import secrets
import select
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any, BinaryIO

from .config import Installation, Obj, decode, digest, encode, validator

RX = 65536
MASK = 2**32 - 1


class Refusal(Exception):
    def __init__(
        self,
        reason: str,
        field: str,
        *,
        enforcer: str = "adapter",
        retry: str = "never",
        **details: Any,
    ):
        native = details.pop("native", None)
        delay = details.pop("retry_after_ms", None)
        self.data: Obj = {"reason": reason, "field": field, **details, "enforcer": enforcer}
        if native is not None:
            self.data["native"] = native
        self.data["retry"] = retry
        if delay is not None:
            self.data["retry_after_ms"] = delay
        super().__init__(reason)


def part(data: bytes, number: int, size: int) -> Obj:
    count = (len(data) + size - 1) // size
    if not 0 <= number < count:
        raise Refusal("out_of_range", "part", value=number, bound=count - 1)
    chunk = data[number * size : (number + 1) * size]
    return {"part": number, "of": count, "b64": base64.b64encode(chunk).decode()}


class Handles:
    def __init__(self, clock: Callable[[], int]):
        self.clock = clock
        self.blobs: dict[str, tuple[int, bytes]] = {}

    def expire(self) -> None:
        now = self.clock()
        self.blobs = {k: v for k, v in self.blobs.items() if v[0] > now}

    def put(self, data: bytes, media: str, ttl_ms: int, handle: str | None = None) -> Obj:
        self.expire()
        handle = handle or "ev:" + secrets.token_hex(12)
        expires = self.clock() + ttl_ms
        self.blobs[handle] = expires, data
        return {
            "handle": handle,
            "bytes": len(data),
            "digest": digest(data),
            "media": media,
            "expires": expires & MASK,
        }

    def read(self, handle: str, index: int, size: int) -> Obj:
        self.expire()
        if handle not in self.blobs:
            raise Refusal("expired", "handle", enforcer="device")
        return {"handle": handle, **part(self.blobs[handle][1], index, size)}


class Node:
    def __init__(
        self,
        install: Installation,
        *,
        clock: Callable[[], int] | None = None,
        boot: str | None = None,
        rev: int = 0,
        cmds: int = 64,
    ):
        self.install = install
        start = time.monotonic_ns()
        self.clock = clock or (lambda: (time.monotonic_ns() - start) // 1_000_000)
        self.boot = boot or secrets.token_hex(4)
        self.rev: int = rev
        self.cmds = cmds
        self.seq = 0
        self.peer_rx = RX
        self.connected = False
        self.handles = Handles(self.clock)
        self.notifications: list[Obj] = []

    def samples(self, refs: list[str]) -> Obj:
        return {"pack": [], "unknown": [{"n": ref, "why": "no_response"} for ref in refs]}

    def read(self, params: Obj) -> Obj:
        if "cmd" in params:
            return {"cmd": params["cmd"], "state": "unknown"}
        if "handle" in params:
            return self.handles.read(params["handle"], params["part"], self.part_size)
        self.seq += 1
        values = self.samples(params["refs"])
        return {"boot": self.boot, "seq": self.seq, "tick": self.clock() & MASK, **values}

    @property
    def part_size(self) -> int:
        return min(1024, (self.peer_rx - 160) * 3 // 4)

    def health(self) -> Obj:
        return {
            "boot": self.boot,
            "tick": self.clock() & MASK,
            "rev": self.rev,
            "latched": [],
            "faults": [],
            "left": {},
            "leases": [],
            "inhibited": [],
            "fw": self.install.site["fw"],
        }

    def dispatch(self, method: str, p: Obj) -> Obj | None:
        if method == "hello":
            if p["thing"] != self.install.config.thing:
                raise Refusal("denied", "thing")
            self.connected = True
            self.peer_rx = min(p["rx"], RX)
            return {
                "v": "nm05",
                "boot": self.boot,
                "rx": RX,
                "tick": self.clock() & MASK,
                "cmds": self.cmds,
            }
        if method == "describe":
            sha = self.install.site["manifest"]
            if "part" in p:
                return {"manifest": sha, **part(self.install.manifest, p["part"], self.part_size)}
            return {
                "model": self.install.model,
                "fw": self.install.site["fw"],
                "manifest": sha,
                "rev": self.rev,
                "refs": [*self.install.installed["properties"], *self.install.actions],
            }
        if method == "health":
            return self.health()
        if method == "read":
            return self.read(p)
        raise Refusal("unsupported", "ref", enforcer="device")

    def owner_request(self, method: str, params: Obj) -> Obj:
        """Handle a private operation on an authority-owned pipe."""
        raise Refusal("unsupported", "ref")

    def exchange(self, line: bytes) -> list[bytes]:
        if len(line) > RX or not line.endswith(b"\n"):
            return []
        ident: str | int | None = None
        try:
            request = decode(line)
        except (ValueError, RecursionError):
            error: Obj = {"code": -32700, "message": "parse error"}
        else:
            ident = request.get("id")
            if type(ident) not in (str, int):
                ident = None
            method = request.get("method")
            if method in ("owner.release", "owner.settle") and (
                self.install.config.launched_by == "authority" and self.connected
            ):
                try:
                    if ident is None or not isinstance(request.get("params"), dict):
                        raise ValueError("invalid owner request")
                    owner_result = self.owner_request(method, request["params"])
                    return [encode({"jsonrpc": "2.0", "id": ident, "result": owner_result}) + b"\n"]
                except Refusal as exc:
                    error = {"code": -32000, "message": "refused", "data": exc.data}
                except (KeyError, TypeError, ValueError, OSError):
                    error = {"code": -32602, "message": "owner request could not be completed"}
            elif method not in (
                "hello",
                "describe",
                "read",
                "health",
                "write",
                "renew",
                "challenge",
                "stop",
            ):
                error = {"code": -32601, "message": "method not found"}
            elif not validator("message-stdio", "#/$defs/request").is_valid(request):
                error = {"code": -32602, "message": "invalid params"}
            else:
                p: Obj = request["params"]
                try:
                    if not self.connected and method != "hello":
                        raise Refusal("denied", "hello")
                    result = self.dispatch(method, p)
                except Refusal as exc:
                    if p.get("dry"):
                        exc.data["dry"] = True
                    error = {"code": -32000, "message": "refused", "data": exc.data}
                else:
                    frames = (
                        []
                        if result is None
                        else [{"jsonrpc": "2.0", "id": ident, "result": result}]
                    )
                    frames.extend(self.notifications)
                    self.notifications.clear()
                    encoded = [encode(frame) + b"\n" for frame in frames]
                    fitting = [raw for raw in encoded if len(raw) <= self.peer_rx]
                    if result is None or len(encoded[0]) <= self.peer_rx:
                        return fitting
                    # A reply lost after dispatch cannot prove that no effect started.
                    if method in ("write", "stop"):
                        return fitting
                    error = {
                        "code": -32000,
                        "message": "refused",
                        "data": {
                            "reason": "unavailable",
                            "field": "rx",
                            "enforcer": "device",
                            "retry": "never",
                        },
                    }
        raw_error = encode({"jsonrpc": "2.0", "id": ident, "error": error}) + b"\n"
        return [raw_error] if len(raw_error) <= self.peer_rx else []


def lines(fd: int, idle: Callable[[], None]) -> Iterator[bytes]:
    """Discard a slow or oversized frame through its LF without buffering its tail."""
    buf = bytearray()
    deadline = 0.0
    dropping = False
    while True:
        timeout = max(0.0, deadline - time.monotonic()) if buf else 1.0
        ready, _, _ = select.select([fd], [], [], timeout)
        if buf and time.monotonic() >= deadline:
            buf.clear()
            dropping = True
        idle()
        if not ready:
            continue
        chunk = os.read(fd, RX)
        if not chunk:
            return
        for fragment in _fragments(chunk):
            if not buf:
                deadline = time.monotonic() + 0.5
            if len(buf) + len(fragment) > RX:
                dropping = True
                buf.clear()
            if not dropping:
                buf.extend(fragment)
            if fragment.endswith(b"\n"):
                if not dropping:
                    yield bytes(buf)
                buf.clear()
                dropping = False


def _fragments(chunk: bytes) -> Iterator[bytes]:
    start = 0
    while start < len(chunk):
        end = chunk.find(b"\n", start)
        if end < 0:
            yield chunk[start:]
            return
        yield chunk[start : end + 1]
        start = end + 1


def _is_stop(line: bytes) -> bool:
    try:
        return decode(line).get("method") == "stop"
    except (ValueError, RecursionError, AttributeError):
        return False


class Requests:
    """Lines read on their own thread, each `stop` ahead of all other work (DC-8, DC-12).

    `stop_pending` is set while a stop waits and none is being served, so that a vendor
    exchange in progress gives way to it, as the gateway's `StopFirst` cuts device waits short.
    """

    def __init__(self) -> None:
        self.stop_pending = threading.Event()
        self._ready = threading.Condition()
        self._stops: deque[bytes] = deque()
        self._rest: deque[bytes] = deque()
        self._serving_stop = False
        self._closed = False

    def read_from(self, fd: int) -> None:
        try:
            for line in lines(fd, lambda: None):
                stop = _is_stop(line)
                with self._ready:
                    (self._stops if stop else self._rest).append(line)
                    if stop and not self._serving_stop:
                        self.stop_pending.set()
                    self._ready.notify()
        finally:
            with self._ready:
                self._closed = True
                self._ready.notify()

    def take(self, idle: Callable[[], None]) -> bytes | None:
        """The next line, stops first; None once the input has ended and all is served."""
        while True:
            with self._ready:
                if self._stops:
                    self._serving_stop = True
                    self.stop_pending.clear()
                    return self._stops.popleft()
                if self._rest:
                    return self._rest.popleft()
                if self._closed:
                    return None
                self._ready.wait(1.0)
            idle()

    def done(self) -> None:
        with self._ready:
            self._serving_stop = False
            if self._stops:
                self.stop_pending.set()


def serve(
    node: Node,
    requests: Requests | None = None,
    fd: int | None = None,
    out: BinaryIO | None = None,
) -> None:
    """Read on a thread of its own and serve on this one, which alone uses the node's journal."""
    requests = requests or Requests()
    sink = out or sys.stdout.buffer
    source = sys.stdin.fileno() if fd is None else fd
    threading.Thread(target=requests.read_from, args=(source,), daemon=True).start()
    while (line := requests.take(node.handles.expire)) is not None:
        try:
            responses = node.exchange(line)
        finally:
            requests.done()
        for response in responses:
            sink.write(response)
        sink.flush()
