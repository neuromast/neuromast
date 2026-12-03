"""The reference node of the v0.5 device contract, in the MicroPython-compatible subset.

A Pico imports this file unchanged. The firmware injects the clock, storage, random source and
board, passes received bytes to `feed`, calls `poll` in its loop and writes back what they return.
"""

import binascii
import hashlib
import json

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

M32 = 1 << 32
PERIOD_MS = 60000
WINDOW_MS = 60000
LINE_MS = 500
PART = 1024
BUDGET = "on_ms_per_min"
_HEX = "0123456789abcdef"
_LOWER = "abcdefghijklmnopqrstuvwxyz"
_NAME = _LOWER + "0123456789_"
_TOKEN = _NAME + _LOWER.upper() + ".:-"
_DRY = ("ref", "args", "cmd", "rev", "dry")
_DRY_TTL = ("ref", "args", "cmd", "rev", "dry", "ttl_ms")
_LIVE = ("ref", "args", "cmd", "rev", "adm", "auth")


class _Bad(Exception):
    """Params that fail step 2 of the check order: error -32602."""


class _Refused(Exception):
    """A refusal: error -32000 and its data."""

    def __init__(self, data: "dict[str, Any]") -> None:
        self.data = data


def _refuse(reason: str, retry: str, after: int | None = None, **facts: "Any") -> _Refused:
    data: dict[str, Any] = {"reason": reason}
    data.update(facts)
    data["retry"] = retry
    if after is not None:
        data["retry_after_ms"] = after
    data["enforcer"] = "device"
    return _Refused(data)


def _error(rid: "Any", code: int, text: str, data: "Any" = None) -> "dict[str, Any]":
    error = {"code": code, "message": text}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": error}


def _hmac(key: bytes, message: bytes) -> bytes:
    if len(key) > 64:
        key = hashlib.sha256(key).digest()
    key = key + bytes(64 - len(key))
    inner = hashlib.sha256(bytes([b ^ 0x36 for b in key]) + message).digest()
    return hashlib.sha256(bytes([b ^ 0x5C for b in key]) + inner).digest()


def _hkdf(ikm: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    """HKDF-SHA-256 for outputs of one block."""
    return _hmac(_hmac(salt, ikm), info + b"\x01")[:length]


def _hex(data: bytes) -> str:
    return binascii.hexlify(data).decode()


def _tag(key: bytes, text: str) -> str:
    return _hex(_hmac(key, text.encode())[:16])


def _same(a: str, b: str) -> bool:
    """Compare two tags without stopping at the first difference."""
    if len(a) != len(b):
        return False
    acc = 0
    for i in range(len(a)):
        acc |= ord(a[i]) ^ ord(b[i])
    return acc == 0


def _diff(a: int, b: int) -> int:
    """`a - b` modulo 2^32, read as signed."""
    return (a - b + (M32 >> 1)) % M32 - (M32 >> 1)


def _parts(a: int, b: int) -> list[tuple[int, int]]:
    """Split the time from `a` to `b` by budget period."""
    out: list[tuple[int, int]] = []
    while a < b:
        end = min(b, (a // PERIOD_MS + 1) * PERIOD_MS)
        out.append((a // PERIOD_MS, end - a))
        a = end
    return out


def _is(value: "Any", kind: type) -> bool:
    return type(value) is kind


def _dumps(value: "Any") -> str:
    """Compact JSON in member order, whatever the platform's `json.dumps` does."""
    if _is(value, dict):
        return "{" + ",".join([json.dumps(k) + ":" + _dumps(value[k]) for k in value]) + "}"
    if _is(value, list):
        return "[" + ",".join([_dumps(v) for v in value]) + "]"
    return json.dumps(value)


def _repeats(text: str) -> bool:
    """Tell whether any object in valid JSON text repeats a name."""
    stack: list[Any] = []
    key = False
    i = 0
    while i < len(text):
        c = text[i]
        if c == '"':
            j = i + 1
            while text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if key:
                name = json.loads(text[i : j + 1])
                if name in stack[-1]:
                    return True
                stack[-1].append(name)
                key = False
            i = j
        elif c == "{":
            stack.append([])
            key = True
        elif c == "[":
            stack.append(None)
        elif c == "}" or c == "]":
            stack.pop()
        elif c == ",":
            key = stack[-1] is not None
        i += 1
    return False


def _chars(value: "Any", allowed: str, low: int, high: int) -> bool:
    if not _is(value, str) or not low <= len(value) <= high:
        return False
    return all([c in allowed for c in value])


def _is_name(value: "Any", longest: int = 32) -> bool:
    return _chars(value, _NAME, 1, longest) and value[0] in _LOWER


def _is_token(value: "Any") -> bool:
    return _chars(value, _TOKEN, 1, 48)


def _is_uint(value: "Any", top: int = M32 - 1) -> bool:
    return _is(value, int) and 0 <= value <= top


def _is_args(args: "Any") -> bool:
    if not _is(args, dict) or len(args) > 8:
        return False
    for name in args:
        value = args[name]
        int32 = _is(value, int) and -(M32 >> 1) <= value < M32 >> 1
        if not _is_name(name, 24) or not (int32 or _is(value, bool) or _is_token(value)):
            return False
    return True


def _is_adm(adm: "Any") -> bool:
    return (
        _is(adm, dict)
        and len(adm) == 2
        and _chars(adm.get("nonce"), _HEX, 16, 32)
        and _is_uint(adm.get("end"))
    )


def _shape(params: "dict[str, Any]", names: tuple[str, ...]) -> None:
    """Params carry exactly these names."""
    if len(params) != len(names):
        raise _Bad()
    for name in names:
        if name not in params:
            raise _Bad()


def _canon(args: "dict[str, Any]") -> str:
    """The canonical form of `args` (section 2.4)."""
    out: list[str] = []
    for name in sorted(args):
        value = args[name]
        if type(value) is bool:
            out.append(name + "=b:" + ("1" if value else "0"))
        elif type(value) is int:
            out.append(name + "=i:" + str(value))
        else:
            out.append(name + "=s:" + value)
    return "&".join(out)


def _manifest_refs(text: str) -> tuple[list[str], list[str]]:
    """Read capability keys in source order from a parsed manifest object."""
    props: list[str] = []
    actions: list[str] = []
    sections = {"properties": props, "actions": actions}
    refs: list[str] | None = None
    depth = i = 0
    while i < len(text):
        c = text[i]
        if c == '"':
            end = i + 1
            while text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            section = refs if depth == 2 else None
            if depth == 1 or section is not None:
                after = end + 1
                while text[after] in " \t\r\n":
                    after += 1
                if text[after] == ":":
                    name = json.loads(text[i : end + 1])
                    if section is None:
                        refs = sections.get(name)
                    else:
                        section.append(name)
            i = end
        elif c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
        i += 1
    return props, actions


class Node:
    """Framing, tags, the check order, the command table, the sheet, admissions, leases, stops."""

    def __init__(
        self,
        manifest: bytes,
        fw: str,
        board: "Any",
        clock: "Callable[[], int]",
        storage: "Any",
        rand: "Callable[[int], bytes]",
        rx: int = 512,
        cmds: int = 8,
    ) -> None:
        described = json.loads(manifest)
        self.manifest = manifest
        self.digest = "sha256:" + _hex(hashlib.sha256(manifest).digest())
        self.model: str = described["version"]["model"]
        self.fw = fw
        self.props, self.action_refs = _manifest_refs(manifest.decode())
        self.outs: dict[str, Any] = described.get("actions", {})
        self.board = board
        self.clock = clock
        self.storage = storage
        self.rand = rand
        self.rx = rx
        self.cmds = cmds
        kept: dict[str, Any] = storage.load()
        self.boots: int = kept.get("boot", 0) + 1
        self.boot = "b" + str(self.boots)
        self.latched: list[str] = kept.get("latched", [])
        self._key(kept.get("s"))
        self._save()
        self._raw = clock() % M32
        self.t = self._raw
        self.rev = 0
        self.seq = 0
        self.table: list[dict[str, Any]] = []
        self.holds: dict[str, dict[str, Any]] = {}
        self.adm: dict[str, dict[str, Any]] = {}
        self.spent: dict[tuple[str, int], int] = {}
        self.session: list[Any] | None = None
        self.pending: tuple[bytes, bytes] | None = None
        self.window = 0
        self._buf = b""
        self._skip = False
        self._first = 0
        self._out: list[bytes] = []
        self._after: list[dict[str, Any]] = []
        for ref in self.outs:
            board.drive(ref, None)

    # The firmware's side.

    def feed(self, data: bytes) -> list[bytes]:
        """Take received bytes and return the lines to send (DC-12)."""
        now = self._settle()
        while data:
            if not self._buf and not self._skip:
                self._first = now
            cut = data.find(b"\n") + 1
            chunk = data[:cut] if cut else data
            data = data[len(chunk) :]
            if not self._skip:
                self._buf += chunk
                if len(self._buf) > self.rx:
                    self._buf = b""
                    self._skip = True
            if cut:
                line = self._buf
                self._buf = b""
                if self._skip:
                    self._skip = False
                else:
                    self._frame(line[:-1])
                    self._flush()
        return self._drain()

    def poll(self) -> list[bytes]:
        """End what is due on the node's clock and return the events to send (DC-9)."""
        self._settle()
        return self._drain()

    def report(self, refs: list[str]) -> list[bytes]:
        """Sample properties unasked, at the capability's period."""
        self._settle()
        self._notify("report", self._sample(refs))
        return self._drain()

    def local_stop(self, scope: str, latched: bool) -> list[bytes]:
        """The local stop for one domain was pressed, or reset at the board (DC-8, DC-28)."""
        now = self._settle()
        if latched:
            self._stop(scope)
        else:
            if scope in self.latched:
                self.latched.remove(scope)
            self.rev += 1
            self._save()
        self._after.append(
            {"kind": "stop", "scope": scope, "latched": latched, "tick": now % M32, "rev": self.rev}
        )
        self._flush()
        return self._drain()

    def open_window(self) -> None:
        """The pairing button was pressed: an unpaired node opens its window (section 7)."""
        if self.s is None:
            self.window = self._tick() + WINDOW_MS

    def wipe(self) -> None:
        """Erase `S` and the command table; stop latches and what was spent stay (section 7)."""
        for ref in self.outs:
            self.board.drive(ref, None)
        self._key(None)
        self.session = self.pending = None
        self.table = []
        self.holds = {}
        self.adm = {}
        self._save()

    # Time, storage and sending.

    def _tick(self) -> int:
        """Milliseconds since boot, counted on through the 32-bit wrap (DC-10)."""
        raw = self.clock() % M32
        self.t += _diff(raw, self._raw)
        self._raw = raw
        return self.t

    def _key(self, secret: str | None) -> None:
        self.s = secret
        self.link = self.auth = b""
        self.thing = ""
        if secret is not None:
            s = binascii.unhexlify(secret)
            self.link = _hkdf(s, bytes(32), b"nm05 link")
            self.auth = _hkdf(s, bytes(32), b"nm05 auth")
            self.thing = "urn:nm:thing:" + _hex(_hkdf(s, bytes(32), b"nm05 id", 8))

    def _save(self) -> None:
        self.storage.save({"boot": self.boots, "s": self.s, "latched": self.latched})

    def _emit(self, counter: int, key: bytes | None, message: "dict[str, Any]") -> None:
        body = _dumps(message)
        head = str(counter)
        tag = "-" if key is None else _tag(key, head + "\n" + body)
        self._out.append((head + "\t" + tag + "\t" + body + "\n").encode())

    def _send(self, message: "dict[str, Any]") -> None:
        """Send under the confirmed session; with none, there is nobody to tell."""
        if self.session is not None:
            self.session[3] += 1
            self._emit(self.session[3], self.session[1], message)

    def _notify(self, method: str, params: "dict[str, Any]") -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _flush(self) -> None:
        for params in self._after:
            self._notify("event", params)
        self._after = []

    def _drain(self) -> list[bytes]:
        out = self._out
        self._out = []
        return out

    # What ends on the node's own clock.

    def _settle(self) -> int:
        """Finish pulses, end leases that ran out or lost an interlock, and drop a slow line."""
        now = self._tick()
        if self._buf and now - self._first > LINE_MS:
            self._buf = b""
            self._skip = True
        for rec in self.table:
            if rec["state"] != "running":
                continue
            if rec["end"] <= now:
                why = "lease_expired" if rec["hold"] else None
            elif self._open_interlock(self.outs[rec["ref"]]) is not None:
                why = "interlock"
            else:
                continue
            if rec["hold"]:
                self.rev += 1
            self.board.drive(rec["ref"], None)
            self._close(rec, why)
        self._flush()
        return now

    def _close(self, rec: "dict[str, Any]", why: str | None) -> None:
        """Record the end of a running command and queue its event."""
        ref: str = rec["ref"]
        rec["state"] = "completed" if why is None else "cancelled"
        kind = "lease" if rec["hold"] else "command"
        event: dict[str, Any] = {"kind": kind, "cmd": rec["cmd"], "state": rec["state"]}
        if why is not None:
            event["why"] = why
        event["basis"] = "reported"
        event["tick"] = self.t % M32
        if rec["hold"]:
            del self.holds[ref]
            event["rev"] = self.rev
        elif why is None and BUDGET in self.outs[ref]["nm:limits"]:
            event["left"] = {BUDGET: self._left(ref)}
        self._after.append(event)

    def _stop(self, scope: str) -> None:
        """Latch a stop domain, or all: void its admissions, end its effects, raise rev (DC-8)."""
        self.rev += 1
        for ref in self.outs:
            domain: str = self.outs[ref]["nm:stop"]
            if scope == "all" or scope == domain:
                if domain not in self.latched:
                    self.latched.append(domain)
                self.adm.pop(ref, None)
                self.board.drive(ref, None)
                for rec in self.table:
                    if rec["ref"] == ref and rec["state"] == "running":
                        self._close(rec, "stop")
        self._save()

    # Step 1: lines and their tags.

    def _frame(self, line: bytes) -> None:
        try:
            fields = line.decode().split("\t")
            counter = int(fields[0])
        except ValueError:
            return
        if len(fields) != 3 or fields[0] != str(counter):
            return
        tag, body = fields[1], fields[2]
        if tag == "-":
            if counter == 0:
                self._untagged(body)
            return
        if self.s is None:
            return
        signed = fields[0] + "\n" + body
        if counter == 0:
            if _same(tag, _tag(self.link, signed)):
                self._emit(0, self.link, self._answer(body, {"hello": self._hello}))
            return
        session = self.session
        pending = self.pending
        if session is not None and counter > session[2] and _same(tag, _tag(session[0], signed)):
            session[2] = counter
        elif pending is not None and counter == 1 and _same(tag, _tag(pending[0], signed)):
            self.session = [pending[0], pending[1], 1, 0]
            self.pending = None
            self.adm = {}
        else:
            return
        self._send(self._answer(body, self._methods()))

    def _untagged(self, body: str) -> None:
        """Answer the bare probe and `pair`; drop every other untagged line (DC-3)."""
        try:
            request = json.loads(body)
        except ValueError:
            return
        if _is(request, dict):
            method = request.get("method")
            if method == "pair" or (method == "describe" and request.get("params") == {}):
                self._emit(
                    0, None, self._answer(body, {"describe": self._probe, "pair": self._pair})
                )

    # Step 2: the JSON-RPC shape.

    def _methods(self) -> "dict[str, Callable[[dict[str, Any]], dict[str, Any]]]":
        return {
            "describe": self._describe,
            "read": self._read,
            "write": self._write,
            "stop": self._stop_request,
            "health": self._health,
            "challenge": self._challenge,
            "renew": self._renew,
        }

    def _answer(
        self, body: str, methods: "dict[str, Callable[[dict[str, Any]], dict[str, Any]]]"
    ) -> "dict[str, Any]":
        try:
            request = json.loads(body)
        except ValueError:
            return _error(None, -32700, "parse error")
        rid = request.get("id") if _is(request, dict) else None
        if not (_is(rid, int) or _is(rid, str)):
            return _error(None, -32600, "invalid request")
        if (
            len(request) != 4
            or request.get("jsonrpc") != "2.0"
            or not _is(request.get("method"), str)
            or "params" not in request
        ):
            return _error(rid, -32600, "invalid request")
        handler = methods.get(request["method"])
        if handler is None:
            return _error(rid, -32601, "method not found")
        try:
            if not _is(request["params"], dict) or _repeats(body):
                raise _Bad()
            return {"jsonrpc": "2.0", "id": rid, "result": handler(request["params"])}
        except _Bad:
            return _error(rid, -32602, "invalid params")
        except _Refused as refused:
            return _error(rid, -32000, "refused", refused.data)

    # Pairing and sessions.

    def _probe(self, params: "dict[str, Any]") -> "dict[str, Any]":
        if self.s is not None:
            return {"model": self.model, "fw": self.fw, "paired": True, "thing": self.thing}
        return {
            "model": self.model,
            "fw": self.fw,
            "manifest": self.digest,
            "paired": False,
            "window_ms": max(0, self.window - self.t),
        }

    def _pair(self, params: "dict[str, Any]") -> "dict[str, Any]":
        _shape(params, ("v", "thing", "s"))
        if params["v"] != "nm05" or not _chars(params["s"], _HEX, 64, 64):
            raise _Bad()
        if self.s is not None or self.window <= self.t:
            raise _Refused(
                {
                    "reason": "denied",
                    "field": "window",
                    "enforcer": "device",
                    "retry": "after_owner",
                }
            )
        self._key(params["s"])
        if params["thing"] != self.thing:
            self._key(None)
            raise _Bad()
        self.window = 0
        self.rev += 1
        self._save()
        lines = ("nm05 pair", self.thing, self.model, self.fw, self.digest)
        return {"thing": self.thing, "proof": _tag(self.link, "\n".join(lines))}

    def _hello(self, params: "dict[str, Any]") -> "dict[str, Any]":
        """Start a session, pending until one frame arrives under its keys (DC-23)."""
        _shape(params, ("v", "thing", "ng", "rx"))
        ng = params["ng"]
        if (
            params["v"] != "nm05"
            or params["thing"] != self.thing
            or not _chars(ng, _HEX, 32, 32)
            or not _is_uint(params["rx"])
            or params["rx"] < 256
        ):
            raise _Bad()
        nd = _hex(self.rand(16))
        salt = binascii.unhexlify(ng) + binascii.unhexlify(nd)
        self.pending = (_hkdf(self.link, salt, b"nm05 g2d"), _hkdf(self.link, salt, b"nm05 d2g"))
        return {
            "v": "nm05",
            "boot": self.boot,
            "ng": ng,
            "nd": nd,
            "rx": self.rx,
            "tick": self.t % M32,
            "cmds": self.cmds,
        }

    # describe, read and health.

    def _describe(self, params: "dict[str, Any]") -> "dict[str, Any]":
        if not params:
            return {
                "model": self.model,
                "fw": self.fw,
                "manifest": self.digest,
                "rev": self.rev,
                "refs": self.props + self.action_refs,
            }
        _shape(params, ("part",))
        part = params["part"]
        of = (len(self.manifest) + PART - 1) // PART
        if not _is_uint(part, of - 1):
            raise _Bad()
        chunk = self.manifest[PART * part : PART * (part + 1)]
        b64 = binascii.b2a_base64(chunk).decode().strip()
        return {"manifest": self.digest, "part": part, "of": of, "b64": b64}

    def _read(self, params: "dict[str, Any]") -> "dict[str, Any]":
        if "handle" in params:
            raise _refuse("unsupported", "never", field="handle")
        if "cmd" in params:
            _shape(params, ("cmd",))
            if not _is_token(params["cmd"]):
                raise _Bad()
            rec = self._find(params["cmd"])
            if rec is None:
                return {"cmd": params["cmd"], "state": "unknown"}
            return {"cmd": rec["cmd"], "state": rec["state"], "basis": "reported"}
        _shape(params, ("refs",))
        refs = params["refs"]
        if not _is(refs, list) or not refs:
            raise _Bad()
        for i in range(len(refs)):
            if not _is_name(refs[i]) or refs[i] in refs[:i]:
                raise _Bad()
        for name in refs:
            if name not in self.props:
                raise _refuse("unsupported", "never", field="ref", value=name)
        return self._sample(refs)

    def _sample(self, refs: list[str]) -> "dict[str, Any]":
        """Each name once: a fresh value in `pack`, or a reason in `unknown` (DC-25)."""
        self.seq += 1
        pack: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        for name in refs:
            value, why = self.board.read(name)
            if why is not None:
                unknown.append({"n": name, "why": why})
            elif type(value) is bool:
                pack.append({"n": name, "vb": value})
            elif type(value) is str:
                pack.append({"n": name, "vs": value})
            else:
                pack.append({"n": name, "v": value})
        out = {"boot": self.boot, "seq": self.seq, "tick": self.t % M32, "pack": pack}
        if unknown:
            out["unknown"] = unknown
        return out

    def _health(self, params: "dict[str, Any]") -> "dict[str, Any]":
        _shape(params, ())
        faults: list[str] = []
        for name in self.props:
            why = self.board.read(name)[1]
            if why is not None:
                faults.append(name + ":" + why)
        interlocks: dict[str, str] = {}
        left: dict[str, Any] = {}
        leases: list[dict[str, Any]] = []
        for ref in self.outs:
            cap = self.outs[ref]
            for name in cap.get("nm:interlocks", ()):
                interlocks[name] = self._interlock(name)
            if BUDGET in cap["nm:limits"]:
                left[ref] = {BUDGET: self._left(ref)}
            hold = self.holds.get(ref)
            if hold is not None:
                leases.append({"cmd": hold["cmd"], "ref": ref, "lease_end": hold["end"] % M32})
        return {
            "boot": self.boot,
            "tick": self.t % M32,
            "rev": self.rev,
            "latched": sorted(self.latched),
            "faults": faults,
            "interlocks": interlocks,
            "left": left,
            "leases": leases,
            "inhibited": ["budget_lost"] if self.t < PERIOD_MS else [],
            "fw": self.fw,
        }

    # The sheet, the budget and the command table.

    def _find(self, cmd: "Any") -> "dict[str, Any] | None":
        for rec in self.table:
            if rec["cmd"] == cmd:
                return rec
        return None

    def _output(self, ref: str) -> "dict[str, Any]":
        """Step 4: `ref` exists and is an output."""
        cap = self.outs.get(ref)
        if cap is None:
            raise _refuse("unsupported", "never", field="ref")
        return cap

    def _gate(self, cap: "dict[str, Any]", rev: int | None = None) -> None:
        """Steps 5 to 7: not inhibited (DC-10), no stop latch, and `rev` is the node's."""
        if self.t < PERIOD_MS:
            raise _refuse("inhibited", "later", PERIOD_MS - self.t, field="budget_lost")
        if cap["nm:stop"] in self.latched:
            raise _refuse("stop_latched", "after_local_reset")
        if rev is not None and rev != self.rev:
            raise _refuse("stale_revision", "new_admission", field="rev", value=rev, bound=self.rev)

    def _units(self, cap: "dict[str, Any]", args: "dict[str, Any]") -> None:
        """Step 8: argument names, types and units, then values, against the sheet."""
        spec: dict[str, Any] = cap["input"]["properties"]
        for name in sorted(args):
            if name not in spec:
                raise _refuse("bad_unit", "never", field=name)
            if "enum" in spec[name]:
                want = str
            else:
                want = bool if spec[name].get("type") == "boolean" else int
            if type(args[name]) is not want:
                raise _refuse("bad_unit", "never", field=name)
        for name in cap["input"].get("required", ()):
            if name not in args:
                raise _refuse("bad_unit", "never", field=name)
        for name in sorted(args):
            value = args[name]
            rule = spec[name]
            bound = None
            if "enum" in rule:
                if value not in rule["enum"]:
                    bound = rule["enum"]
            elif type(value) is int:
                if value < rule.get("minimum", value):
                    bound = rule["minimum"]
                elif value > rule.get("maximum", value):
                    bound = rule["maximum"]
            if bound is not None:
                facts: dict[str, Any] = {"field": name, "value": value}
                if "unit" in rule:
                    facts["unit"] = rule["unit"]
                facts["bound"] = bound
                raise _refuse("out_of_range", "never", **facts)

    def _hold_limit(self, lim: dict[str, int], since: int, end: int) -> None:
        """Step 8: continuous on-time, from when the output last left its safe state."""
        if "max_hold_ms" in lim and end - since > lim["max_hold_ms"]:
            raise _refuse(
                "out_of_range",
                "never",
                field="max_hold_ms",
                value=end - since,
                unit="ms",
                bound=lim["max_hold_ms"],
            )

    def _interlock(self, name: str) -> str:
        state = self.board.read(name)[0]
        return state if state == "closed" or state == "open" else "unknown"

    def _open_interlock(self, cap: "dict[str, Any]") -> str | None:
        """The first interlock the output names that does not read `closed`."""
        for name in cap.get("nm:interlocks", ()):
            if self._interlock(name) != "closed":
                return name
        return None

    def _interlocks(self, cap: "dict[str, Any]") -> None:
        """Step 9: each interlock the output names reads `closed`."""
        name = self._open_interlock(cap)
        if name is not None:
            raise _refuse("interlock", "after_owner", field=name, value=self._interlock(name))

    def _left(self, ref: str) -> int:
        """What is left of the budget in this period; nothing while the tally is lost."""
        if self.t < PERIOD_MS:
            return 0
        budget: int = self.outs[ref]["nm:limits"][BUDGET]
        return budget - self.spent.get((ref, self.t // PERIOD_MS), 0)

    def _fits(self, ref: str, a: int, b: int) -> None:
        """Step 10: the budget covers the time from `a` to `b` in every period it falls in."""
        budget = self.outs[ref]["nm:limits"].get(BUDGET)
        if budget is None:
            return
        for period, ms in _parts(a, b):
            left = budget - self.spent.get((ref, period), 0)
            if ms > left:
                wait = (period + 1) * PERIOD_MS - self.t
                raise _refuse(
                    "over_budget", "later", wait, field=BUDGET, value=ms, unit="ms", bound=left
                )

    def _charge(self, ref: str, a: int, b: int) -> None:
        if BUDGET in self.outs[ref]["nm:limits"]:
            now = self.t // PERIOD_MS
            self.spent = {k: v for k, v in self.spent.items() if k[1] >= now}
            for period, ms in _parts(a, b):
                self.spent[(ref, period)] = self.spent.get((ref, period), 0) + ms

    # challenge, write, renew and stop.

    def _challenge(self, params: "dict[str, Any]") -> "dict[str, Any]":
        """Issue an admission whose deadline is fixed now, on the node's clock (section 3.3)."""
        _shape(params, ("ref", "cmd", "ttl_ms", "an"))
        ref, cmd, ttl, an = params["ref"], params["cmd"], params["ttl_ms"], params["an"]
        named = _is_name(ref) and _is_token(cmd) and _chars(an, _HEX, 16, 16)
        if not named or not _is_uint(ttl) or ttl < 1:
            raise _Bad()
        cap = self._output(ref)
        self._gate(cap)
        now = self.t
        end = now + min(ttl, cap["nm:limits"]["max_window_ms"])
        nonce = _hex(self.rand(8))
        self.adm[ref] = {"nonce": nonce, "end": end, "cmd": cmd}
        lines = ("nm05 chal", self.thing, self.boot, an, nonce)
        lines += (str(self.rev), str(now % M32), str(end % M32), ref, cmd)
        return {
            "nonce": nonce,
            "boot": self.boot,
            "rev": self.rev,
            "now": now % M32,
            "end": end % M32,
            "proof": _tag(self.auth, "\n".join(lines)),
        }

    def _admitted(self, params: "dict[str, Any]", label: str, signed: str) -> "dict[str, Any]":
        """Steps 12 and 13: the unused admission for this `ref` and `cmd`, and its tag."""
        ref, cmd, sent = params["ref"], params["cmd"], params["adm"]
        adm = self.adm.get(ref)
        if (
            adm is None
            or adm["nonce"] != sent["nonce"]
            or adm["end"] % M32 != sent["end"]
            or adm["cmd"] != cmd
        ):
            raise _refuse("expired", "new_admission", field="adm.nonce")
        lines = (label, self.thing, self.boot, adm["nonce"], str(sent["end"]), cmd, ref)
        if not _same(params["auth"], _tag(self.auth, "\n".join(lines) + signed)):
            raise _refuse("auth_failed", "never", field="auth")
        return adm

    def _write(self, params: "dict[str, Any]") -> "dict[str, Any]":
        dry = "dry" in params
        if dry:
            ttl = params.get("ttl_ms", 1)
            _shape(params, _DRY_TTL if "ttl_ms" in params else _DRY)
            ok = params["dry"] is True and _is_uint(ttl) and ttl >= 1
        else:
            _shape(params, _LIVE)
            ok = _is_adm(params["adm"]) and _chars(params["auth"], _HEX, 32, 32)
        if not (
            ok
            and _is_name(params["ref"])
            and _is_args(params["args"])
            and _is_token(params["cmd"])
            and _is_uint(params["rev"])
        ):
            raise _Bad()
        try:
            return self._checked_write(params, dry)
        except _Refused as refused:
            data = refused.data
            if dry:
                data["dry"] = True
            elif data["reason"] != "command_conflict":
                sent = params["adm"]
                lines = ("nm05 refuse", self.thing, self.boot, sent["nonce"], str(sent["end"]))
                lines += (params["cmd"], params["ref"], str(self.rev), data["reason"])
                data["boot"] = self.boot
                data["rev"] = self.rev
                data["proof"] = _tag(self.auth, "\n".join(lines))
            raise

    def _checked_write(self, params: "dict[str, Any]", dry: bool) -> "dict[str, Any]":
        """Steps 3 to 15 of the check order (section 3.1)."""
        ref: str = params["ref"]
        args: dict[str, Any] = params["args"]
        cmd: str = params["cmd"]
        now = self.t
        canon = _canon(args)
        rec = self._find(cmd)
        if rec is not None:
            if rec["ref"] != ref or rec["canon"] != canon:
                raise _refuse("command_conflict", "never", field="cmd")
            again = dict(rec["result"])
            again["state"] = rec["state"]
            if rec["state"] != "running":
                again["basis"] = "reported"
            again["dup"] = True
            return again
        cap = self._output(ref)
        self._gate(cap, params["rev"])
        lim: dict[str, int] = cap["nm:limits"]
        self._units(cap, args)
        hold = self.holds.get(ref)
        held = cap["nm:type"] in ("switch", "level")
        safe = False
        since = now
        if held:
            safe = args == cap["nm:safe"] if type(cap["nm:safe"]) is dict else not args["on"]
            if dry:
                end = now + min(params.get("ttl_ms", lim["max_window_ms"]), lim["max_window_ms"])
            else:
                end = now + _diff(params["adm"]["end"], now % M32)
            if hold is not None:
                since = hold["since"]
            if safe:
                end = now
            else:
                self._hold_limit(lim, since, end)
        else:
            if "for_ms" not in args:
                raise _refuse("bad_unit", "never", field="for_ms")
            ms: int = args["for_ms"]
            top = lim["max_window_ms"] - lim["settle_ms"]
            if "max_on_ms" in lim and lim["max_on_ms"] < top:
                top = lim["max_on_ms"]
            if ms > top:
                raise _refuse(
                    "out_of_range", "never", field="for_ms", value=ms, unit="ms", bound=top
                )
            end = now + ms
        if not safe:
            self._interlocks(cap)
        self._fits(ref, now, end)
        finished: Any = None
        soonest = 0
        for other in self.table:
            if other["state"] != "running":
                finished = finished or other
            elif other["ref"] == ref and not other["hold"]:
                raise _refuse("busy", "later", other["end"] - now, field="ref")
            elif soonest == 0 or other["end"] < soonest:
                soonest = other["end"]
        if len(self.table) >= self.cmds and finished is None:
            raise _refuse("busy", "later", soonest - now, field="cmd")
        if dry:
            return {"cmd": cmd, "dry": True}
        adm = self._admitted(params, "nm05 auth", "\n" + str(params["rev"]) + "\n" + canon)
        effect = 0 if held else end - now
        late = now + effect + lim["settle_ms"]
        if late > adm["end"] or (held and now >= adm["end"]):
            raise _refuse(
                "expired",
                "new_admission",
                field="adm.end",
                value=late % M32,
                unit="ms",
                bound=adm["end"] % M32,
            )
        del self.adm[ref]
        self.rev += 1
        if len(self.table) >= self.cmds:
            self.table.remove(finished)
        if hold is not None:
            self._close(hold, "replaced")
        result: dict[str, Any] = {"cmd": cmd, "state": "running", "rev": self.rev}
        if safe:
            result = {"cmd": cmd, "state": "completed", "basis": "reported", "rev": self.rev}
        else:
            self._charge(ref, now, end)
            if held:
                result["lease_end"] = end % M32
                if BUDGET in lim:
                    result["left"] = {BUDGET: self._left(ref)}
            else:
                result["until"] = end % M32
        rec = {
            "cmd": cmd,
            "ref": ref,
            "canon": canon,
            "state": result["state"],
            "result": result,
            "end": end,
            "since": since,
            "hold": held and not safe,
        }
        self.table.append(rec)
        if rec["hold"]:
            self.holds[ref] = rec
        self.board.drive(ref, None if safe else args)
        return result

    def _renew(self, params: "dict[str, Any]") -> "dict[str, Any]":
        """Extend a live hold; the node charges the added time and applies its sheet again."""
        _shape(params, ("ref", "cmd", "rev", "adm", "auth"))
        ref, cmd = params["ref"], params["cmd"]
        named = _is_name(ref) and _is_token(cmd) and _is_uint(params["rev"])
        if not (named and _is_adm(params["adm"]) and _chars(params["auth"], _HEX, 32, 32)):
            raise _Bad()
        hold = self.holds.get(ref)
        if hold is None or hold["cmd"] != cmd:
            raise _refuse("expired", "never", field="cmd")
        cap = self.outs[ref]
        self._gate(cap, params["rev"])
        now = self.t
        end = now + _diff(params["adm"]["end"], now % M32)
        if end <= hold["end"]:
            raise _refuse(
                "out_of_range",
                "never",
                field="adm.end",
                value=end % M32,
                unit="ms",
                bound=hold["end"] % M32,
            )
        self._hold_limit(cap["nm:limits"], hold["since"], end)
        self._interlocks(cap)
        self._fits(ref, hold["end"], end)
        self._admitted(params, "nm05 renew", "\n" + str(params["rev"]))
        del self.adm[ref]
        self._charge(ref, hold["end"], end)
        hold["end"] = end
        result = {"cmd": cmd, "lease_end": end % M32}
        if BUDGET in cap["nm:limits"]:
            result["left"] = {BUDGET: self._left(ref)}
        return result

    def _stop_request(self, params: "dict[str, Any]") -> "dict[str, Any]":
        """`stop` needs no admission and runs steps 1 and 2 only (DC-8)."""
        _shape(params, ("scope", "cmd"))
        scope = params["scope"]
        known = scope == "all"
        for ref in self.outs:
            known = known or self.outs[ref]["nm:stop"] == scope
        if not known or not _is_token(params["cmd"]):
            raise _Bad()
        self._stop(scope)
        return {
            "cmd": params["cmd"],
            "latched": True,
            "state": "safe",
            "basis": "reported",
            "rev": self.rev,
        }
