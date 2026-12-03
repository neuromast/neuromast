"""Frame tags the node must refuse: a tag of the wrong length, and any tag before pairing."""

from neuromast.contract.canonical import wire_json
from neuromast.contract.keys import tag16
from neuromast.sim.port import Clock, SimPort

from .support import Gateway, session


def _line(counter: str, tag: str, body: bytes) -> bytes:
    return counter.encode() + b"\t" + tag.encode() + b"\t" + body + b"\n"


def test_a_tag_of_the_wrong_length_is_dropped_with_no_effect() -> None:
    gateway = session()
    assert gateway.write("glow", {"on": True}, "h1")["state"] == "running"
    assert gateway.keys is not None
    before = gateway.call("health", {})
    counter = str(gateway.sent + 1)
    request = {"jsonrpc": "2.0", "id": 99, "method": "stop", "params": {"scope": "all", "cmd": "s"}}
    body = wire_json(request).encode()
    right = tag16(gateway.keys.g2d, counter.encode() + b"\n" + body)
    for tag in ("", right[:31], right + "0"):
        assert gateway.exchange(_line(counter, tag, body)) == []
    assert gateway.port.plant.outputs["glow"] == {"on": True}
    after = gateway.call("health", {})
    assert (after["latched"], after["rev"], after["leases"]) == (
        [],
        before["rev"],
        before["leases"],
    )
    assert gateway.events == []


def test_an_unpaired_node_answers_no_tagged_line() -> None:
    gateway = Gateway(SimPort(Clock()))
    assert gateway.port.node.s is None
    hello = {"v": "nm05", "thing": "", "ng": "a0" * 16, "rx": 8192}
    body = wire_json({"jsonrpc": "2.0", "id": 1, "method": "hello", "params": hello}).encode()
    assert gateway.exchange(_line("0", tag16(b"", b"0\n" + body), body)) == []
    body = wire_json({"jsonrpc": "2.0", "id": 2, "method": "health", "params": {}}).encode()
    assert gateway.exchange(_line("1", tag16(b"", b"1\n" + body), body)) == []
    assert gateway.port.node.pending is None and gateway.port.node.session is None
