"""Node rules the golden vectors leave open: a pending hello (DC-23) and settling (DC-15)."""

from typing import Any

from neuromast.contract.tags import auth_tag

from .support import AUTHORITY, LINK, THING, Gateway, session


def _ready(settle_ms: int = 0) -> Gateway:
    """A confirmed session past the boot inhibit, with `settle_ms` on every output."""
    gateway = session()
    gateway.port.clock.ms = 200000
    for output in gateway.port.node.outs.values():
        output["nm:limits"]["settle_ms"] = settle_ms
    return gateway


def _write_under(gateway: Gateway, admission: Any, args: dict[str, Any], cmd: str) -> Any:
    """Send a live write under an admission taken earlier."""
    c = admission
    auth = auth_tag(AUTHORITY, THING, c["boot"], c["nonce"], c["end"], cmd, "lamp", c["rev"], args)
    adm = {"nonce": c["nonce"], "end": c["end"]}
    params = {"ref": "lamp", "args": args, "cmd": cmd, "rev": c["rev"], "adm": adm, "auth": auth}
    return gateway.call("write", params)


def test_a_pending_hello_keeps_the_session_and_its_admissions() -> None:
    gateway = _ready()
    admission = gateway.admit("lamp", "c1")
    # A second gateway opens a session on the link key and never confirms it (DC-23).
    hello = {"v": "nm05", "thing": THING, "ng": "b1" * 16, "rx": 8192}
    assert "result" in gateway.ask(LINK, 0, "hello", hello)
    assert _write_under(gateway, admission, {"for_ms": 50}, "c1")["state"] == "running"


def test_a_pulse_and_its_settling_must_fit_the_admission() -> None:
    gateway = _ready(settle_ms=100)
    refused = gateway.write("lamp", {"for_ms": 450}, "c1", ttl_ms=500)
    assert (refused["reason"], refused["field"]) == ("expired", "adm.end")
    assert refused["value"] - refused["bound"] == 50
    assert gateway.write("lamp", {"for_ms": 400}, "c2", ttl_ms=500)["state"] == "running"


def test_settling_shortens_the_longest_pulse() -> None:
    gateway = _ready(settle_ms=200)  # the lamp's window is 600 ms, so 400 ms is the bound
    refused = gateway.write("lamp", {"for_ms": 450}, "c1")
    assert (refused["reason"], refused["field"]) == ("out_of_range", "for_ms")
    assert refused["bound"] == 400
    assert gateway.write("lamp", {"for_ms": 400}, "c2")["state"] == "running"


def test_a_hold_admission_shorter_than_settling_is_refused() -> None:
    gateway = _ready(settle_ms=100)
    refused = gateway.write("glow", {"on": True}, "c1", ttl_ms=50)
    assert (refused["reason"], refused["field"]) == ("expired", "adm.end")
