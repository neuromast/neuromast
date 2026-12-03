"""The golden vectors and the public test keys of design/v0.5."""

import json
from pathlib import Path
from typing import Any

from neuromast.contract.args import ArgValue
from neuromast.contract.authority import Challenge
from neuromast.contract.canonical import wire_json
from neuromast.contract.frame import Frame, encode_frame, parse_frame
from neuromast.contract.keys import SessionKeys, authority_key, link_key, session_keys, thing_id
from neuromast.contract.tags import auth_tag, renew_tag
from neuromast.data import VECTORS as PACKAGED
from neuromast.sim.port import Clock, SimPort

DESIGN = Path(__file__).resolve().parents[2] / "design" / "v0.5"  # only test_data reads it
VECTORS = PACKAGED

KEYS: dict[str, Any] = json.loads((VECTORS / "keys-nm05.json").read_text())
SECRET = bytes.fromhex(KEYS["secret_S"])
LINK = link_key(SECRET)
AUTHORITY = authority_key(SECRET)
THING = thing_id(SECRET)


def jsonl(name: str) -> list[dict[str, Any]]:
    """Load one vector file, a JSON object per line."""
    return [json.loads(line) for line in (VECTORS / name).read_text().splitlines()]


SERIAL = jsonl("serial-nm05.jsonl")


class Gateway:
    """A scripted driver host and authority service, built on the contract library."""

    def __init__(self, port: SimPort, at: int = 100000) -> None:
        self.port = port
        self.port.clock.ms = at
        self.keys: SessionKeys | None = None
        self.sent = self.received = self.ids = 0
        self.events: list[dict[str, Any]] = []

    def exchange(self, line: bytes) -> list[Frame]:
        """Send one line and parse whatever comes back."""
        self.port.write(line)
        return [parse_frame(reply) for reply in self.port.read().splitlines()]

    def ask(self, key: bytes | None, counter: int, method: str, params: Any) -> Any:
        """Send one request on a link-key or untagged line and return its `result` or `error`."""
        self.ids += 1
        body = wire_json({"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params})
        (frame,) = self.exchange(encode_frame(key, counter, body.encode()))
        assert key is None or frame.verifies(key)
        return json.loads(frame.body)

    def pair(self) -> Any:
        """Press the button and pair with the public test secret."""
        self.port.node.open_window()
        params = {"v": "nm05", "thing": THING, "s": SECRET.hex()}
        return self.ask(None, 0, "pair", params)

    def hello(self) -> None:
        """Open a session; the next call confirms it."""
        ng = "a0" * 16
        params = {"v": "nm05", "thing": THING, "ng": ng, "rx": 8192}
        result = self.ask(LINK, 0, "hello", params)["result"]
        self.keys = session_keys(LINK, ng, result["nd"])
        self.sent = self.received = 0

    def poll(self) -> None:
        """Collect the events the node sends unasked."""
        self.take(self.exchange(b""))

    def take(self, frames: list[Frame]) -> list[Any]:
        """Check each frame's tag and counter; keep events apart from replies."""
        assert self.keys is not None
        replies: list[Any] = []
        for frame in frames:
            assert frame.verifies(self.keys.d2g) and frame.counter == self.received + 1
            self.received = frame.counter
            message = json.loads(frame.body)
            if message.get("method") == "event":
                self.events.append(message["params"])
            else:
                replies.append(message)
        return replies

    def raw(self, body: bytes) -> Any:
        """Send bytes as the next session frame and return the reply."""
        assert self.keys is not None
        self.sent += 1
        (reply,) = self.take(self.exchange(encode_frame(self.keys.g2d, self.sent, body)))
        return reply

    def call(self, method: str, params: Any) -> Any:
        """Send one request under the session and return its `result`, or its refusal's `data`."""
        self.ids += 1
        request = {"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params}
        reply = self.raw(wire_json(request).encode())
        assert reply["id"] == self.ids
        return reply["result"] if "result" in reply else reply["error"].get("data", reply["error"])

    def admit(self, ref: str, cmd: str, ttl_ms: int = 2000) -> Any:
        """Take a challenge and verify its proof, as the authority service does (DC-30)."""
        an = f"{self.ids:016x}"
        r = self.call("challenge", {"ref": ref, "cmd": cmd, "ttl_ms": ttl_ms, "an": an})
        if "proof" in r:
            assert Challenge(
                an, r["nonce"], r["boot"], r["rev"], r["now"], r["end"], ref, cmd, r["proof"]
            ).verifies(AUTHORITY, THING)
        return r

    def write(self, ref: str, args: dict[str, ArgValue], cmd: str, ttl_ms: int = 2000) -> Any:
        """Admit and send a live write."""
        c = self.admit(ref, cmd, ttl_ms)
        auth = auth_tag(AUTHORITY, THING, c["boot"], c["nonce"], c["end"], cmd, ref, c["rev"], args)
        adm = {"nonce": c["nonce"], "end": c["end"]}
        params = {"ref": ref, "args": args, "cmd": cmd, "rev": c["rev"], "adm": adm, "auth": auth}
        return self.call("write", params)

    def renew(self, ref: str, cmd: str, ttl_ms: int, **change: Any) -> Any:
        """Admit and send a renewal; `change` overrides params, to test what a node refuses."""
        c = self.admit(ref, cmd, ttl_ms)
        auth = renew_tag(AUTHORITY, THING, c["boot"], c["nonce"], c["end"], cmd, ref, c["rev"])
        adm = {"nonce": c["nonce"], "end": c["end"]}
        params = {"ref": ref, "cmd": cmd, "rev": c["rev"], "adm": adm, "auth": auth}
        return self.call("renew", {**params, **change})


def session(at: int = 100000) -> Gateway:
    """A simulated node, paired and in a confirmed session."""
    gateway = Gateway(SimPort(Clock()), at)
    gateway.pair()
    gateway.hello()
    assert gateway.call("health", {})["rev"] == 1
    return gateway
