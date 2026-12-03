"""Checks in the node core that only a boundary or a near miss can show (sections 2 and 3)."""

from typing import Any

from neuromast.contract.args import ArgValue
from neuromast.contract.canonical import wire_json
from neuromast.contract.frame import parse_frame
from neuromast.contract.keys import tag16
from neuromast.contract.tags import auth_tag

from .support import AUTHORITY, LINK, THING, Gateway, session


def live(
    gateway: Gateway, c: Any, ref: str, args: dict[str, ArgValue], cmd: str, end: int, rev: int
) -> Any:
    """A live write on admission `c`, tagged correctly for the `cmd`, `end` and `rev` it carries."""
    auth = auth_tag(AUTHORITY, THING, c["boot"], c["nonce"], end, cmd, ref, rev, args)
    adm = {"nonce": c["nonce"], "end": end}
    params = {"ref": ref, "args": args, "cmd": cmd, "rev": rev, "adm": adm, "auth": auth}
    return gateway.call("write", params)


def test_an_admission_binds_its_end_and_its_cmd() -> None:
    gateway = session()
    c = gateway.admit("glow", "h1")
    for cmd, end in (("h1", c["end"] - 1), ("h2", c["end"])):
        refused = live(gateway, c, "glow", {"on": True}, cmd, end, c["rev"])
        assert (refused["reason"], refused["field"], refused["retry"]) == (
            "expired",
            "adm.nonce",
            "new_admission",
        )
    assert live(gateway, c, "glow", {"on": True}, "h1", c["end"], c["rev"])["state"] == "running"


def test_a_stop_voids_the_admissions_of_its_domain() -> None:
    gateway = session()
    c = gateway.admit("glow", "h1")
    gateway.call("stop", {"scope": "glow", "cmd": "s1"})
    gateway.take([parse_frame(line) for line in gateway.port.node.local_stop("glow", False)])
    rev = gateway.call("health", {})["rev"]
    refused = live(gateway, c, "glow", {"on": True}, "h1", c["end"], rev)
    assert (refused["reason"], refused["field"]) == ("expired", "adm.nonce")
    assert gateway.port.plant.outputs["glow"] is None


def test_a_wipe_during_a_hold_leaves_every_output_safe() -> None:
    gateway = session()
    assert gateway.write("glow", {"on": True}, "h1")["state"] == "running"
    assert gateway.port.plant.outputs["glow"] == {"on": True}
    gateway.port.node.wipe()
    assert set(gateway.port.plant.outputs.values()) == {None}


def dry(gateway: Gateway, ref: str, args: dict[str, Any]) -> Any:
    rev = gateway.call("health", {})["rev"]
    return gateway.call("write", {"ref": ref, "args": args, "cmd": "dry", "rev": rev, "dry": True})


def test_args_carry_at_most_eight_members() -> None:
    gateway = session()
    eight = dry(gateway, "lamp", {f"a{i}": 1 for i in range(8)})
    assert (eight["reason"], eight["field"]) == ("bad_unit", "a0")
    nine = dry(gateway, "lamp", {f"a{i}": 1 for i in range(9)})
    assert nine == {"code": -32602, "message": "invalid params"}


def test_an_argument_is_a_signed_32_bit_integer() -> None:
    gateway = session()
    low = dry(gateway, "lamp", {"for_ms": -(2**31)})
    assert (low["reason"], low["value"], low["bound"]) == ("out_of_range", -(2**31), 1)
    beyond = dry(gateway, "lamp", {"for_ms": -(2**31) - 1})
    assert beyond == {"code": -32602, "message": "invalid params"}


def test_a_hold_at_its_admission_end_is_refused() -> None:
    gateway = session()
    c = gateway.admit("glow", "h1", 100)
    gateway.port.clock.ms += 100
    refused = live(gateway, c, "glow", {"on": True}, "h1", c["end"], c["rev"])
    assert (refused["reason"], refused["field"], refused["value"], refused["bound"]) == (
        "expired",
        "adm.end",
        c["end"],
        c["end"],
    )
    assert gateway.port.plant.outputs["glow"] is None


def test_a_renewal_must_end_after_the_lease() -> None:
    gateway = session()
    assert gateway.write("glow", {"on": True}, "h1", 1000)["lease_end"] == 101000
    same = gateway.renew("glow", "h1", 1000)
    assert (same["reason"], same["field"], same["value"], same["bound"]) == (
        "out_of_range",
        "adm.end",
        101000,
        101000,
    )


def test_max_hold_ms_allows_its_bound_and_refuses_one_more() -> None:
    gateway = session()
    assert gateway.write("dimmer", {"level_pct": 40}, "d1", 2000)["lease_end"] == 102000
    gateway.port.clock.ms += 1000
    assert gateway.renew("dimmer", "d1", 2000)["lease_end"] == 103000
    gateway.port.clock.ms += 1
    over = gateway.renew("dimmer", "d1", 2000)
    assert (over["reason"], over["field"], over["value"], over["bound"]) == (
        "out_of_range",
        "max_hold_ms",
        3001,
        3000,
    )


def test_hello_needs_a_receive_limit_of_at_least_256() -> None:
    gateway = Gateway(session().port)
    hello = {"v": "nm05", "thing": THING, "ng": "a0" * 16, "rx": 255}
    assert gateway.ask(LINK, 0, "hello", hello)["error"]["code"] == -32602
    assert gateway.ask(LINK, 0, "hello", {**hello, "rx": 256})["result"]["v"] == "nm05"


def test_a_counter_not_in_canonical_form_is_dropped() -> None:
    gateway = session()
    assert gateway.keys is not None
    body = wire_json({"jsonrpc": "2.0", "id": 99, "method": "health", "params": {}}).encode()
    for counter in (f"+{gateway.sent + 1}", f"0{gateway.sent + 1}"):
        head = counter.encode()
        tag = tag16(gateway.keys.g2d, head + b"\n" + body).encode()
        assert gateway.exchange(head + b"\t" + tag + b"\t" + body + b"\n") == []
    assert gateway.call("health", {})["rev"] == 1


def test_an_invalid_request_echoes_a_readable_id() -> None:
    gateway = session()
    extra = b'{"jsonrpc":"2.0","id":"x","method":"health","params":{},"extra":1}'
    reply = gateway.raw(extra)
    assert (reply["id"], reply["error"]["code"]) == ("x", -32600)
    unreadable = b'{"jsonrpc":"2.0","id":[1],"method":"health","params":{}}'
    assert gateway.raw(unreadable)["id"] is None
