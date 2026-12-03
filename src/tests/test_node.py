"""The node core beyond the golden vectors: framing, shapes, the sheet, stops, the table."""
# pyright: reportPrivateUsage=false

import hashlib
import hmac
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.args import ArgValue, canonical_args
from neuromast.contract.canonical import wire_json
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.keys import hkdf, tag16
from neuromast.node import core
from neuromast.sim.plant import FW, MANIFEST, Plant
from neuromast.sim.port import Clock, FileStore, Memory, RealClock, SimPort

from .support import LINK, SECRET, THING, Gateway, session


def test_core_primitives_match_the_library() -> None:
    for key in (b"k", bytes(range(64)), bytes(range(100))):
        assert core._hmac(key, b"message") == hmac.new(key, b"message", hashlib.sha256).digest()
        assert core._tag(key, "a\nb") == tag16(key, b"a\nb")
    assert core._hkdf(SECRET, bytes(32), b"nm05 id", 8) == hkdf(SECRET, bytes(32), b"nm05 id", 8)
    args: dict[str, ArgValue] = {"on": True, "off": False, "n": -3, "msg": "ok"}
    assert core._canon(args) == canonical_args(args)
    value = {"a": [1, True, None, 'x"\n'], "b": {"c": -1}}
    assert core._dumps(value) == wire_json(value)
    assert core._diff(104, 4294967000) == 400


@pytest.mark.parametrize(
    ("text", "repeats"),
    [
        ('{"a":1,"b":{"a":1},"c":[{"a":1},{"a":2}]}', False),
        ('{"a":1,"a":2}', True),
        ('{"a":{"b":1,"b":2}}', True),
        ('{"a":[{},{"b":1,"c":"b","b":2}]}', True),
        ('{"a":"a","b":["a","b","a"],"c":"\\"a\\""}', False),
        ('{"a":1,"\\u0061":2}', True),
        ('{"a":{},"b":[],"c":[[],{}],"d":1}', False),
    ],
)
def test_repeated_names(text: str, repeats: bool) -> None:
    json.loads(text)
    assert core._repeats(text) is repeats


def test_lines_a_node_drops() -> None:
    gateway = session()
    for line in (b"\xff\n", b"x\t-\t{}\n", b"1\t-\n", b"01\t-\t{}\n", b"1\t-\t{}\n", b"0\t-\t{\n"):
        assert gateway.exchange(line) == []
    assert gateway.exchange(b'0\t-\t[]\n0\t-\t{"method":"health"}\n') == []
    assert gateway.exchange(b"5\tabc\t{}\n") == []
    assert gateway.call("health", {})["rev"] == 1


def test_a_split_line_and_a_slow_line() -> None:
    gateway = session()
    assert gateway.keys is not None
    body = b'{"jsonrpc":"2.0","id":1,"method":"health","params":{}}'
    line = encode_frame(gateway.keys.g2d, 2, body)
    assert gateway.exchange(line[:20]) == []
    gateway.port.clock.ms += 500
    assert len(gateway.take(gateway.exchange(line[20:]))) == 1
    line = encode_frame(gateway.keys.g2d, 3, body)
    assert gateway.exchange(line[:20]) == []
    gateway.port.clock.ms += 501
    assert gateway.exchange(line[20:]) == []
    assert len(gateway.take(gateway.exchange(line))) == 1


def test_an_over_long_line_in_pieces() -> None:
    gateway = session()
    assert gateway.exchange(b"x" * 600) == []
    assert gateway.exchange(b"y" * 600 + b"\n") == []
    assert gateway.call("health", {})["rev"] == 1


@pytest.mark.parametrize(
    ("body", "code", "rid"),
    [
        (b"{", -32700, None),
        (b"[]", -32600, None),
        (b'{"jsonrpc":"2.0","id":true,"method":"health","params":{}}', -32600, None),
        (b'{"jsonrpc":"2.0","id":1,"method":["health"],"params":{}}', -32600, 1),
        (b'{"jsonrpc":"2.0","id":1,"method":"health"}', -32600, 1),
        (b'{"jsonrpc":"1.0","id":1,"method":"health","params":{}}', -32600, 1),
        (b'{"jsonrpc":"2.0","id":"a","method":"hello","params":{}}', -32601, "a"),
        (b'{"jsonrpc":"2.0","id":1,"method":"health","params":[]}', -32602, 1),
        (b'{"jsonrpc":"2.0","id":1,"method":"health","params":{"a":1}}', -32602, 1),
        (b'{"jsonrpc":"2.0","id":1,"method":"read","params":{"cmd":"c","cmd":"c"}}', -32602, 1),
    ],
)
def test_json_rpc_errors(body: bytes, code: int, rid: Any) -> None:
    reply = session().raw(body)
    assert (reply["error"]["code"], reply["id"]) == (code, rid)


BAD_PARAMS: list[tuple[str, dict[str, Any]]] = [
    ("describe", {"part": 2}),
    ("describe", {"part": -1}),
    ("describe", {"part": 0, "more": 1}),
    ("read", {"cmd": "no spaces"}),
    ("read", {"refs": []}),
    ("read", {"refs": "soil_raw"}),
    ("read", {"refs": ["soil_raw", "soil_raw"]}),
    ("read", {"refs": [7]}),
    ("read", {}),
    ("stop", {"scope": "nowhere", "cmd": "s"}),
    ("stop", {"scope": "all", "cmd": ""}),
    ("stop", {"scope": "all"}),
    ("challenge", {"ref": "lamp", "cmd": "c", "ttl_ms": 0, "an": "0" * 16}),
    ("challenge", {"ref": "lamp", "cmd": "c", "ttl_ms": 5, "an": "XYZ"}),
    ("challenge", {"ref": "Lamp", "cmd": "c", "ttl_ms": 5, "an": "0" * 16}),
    ("challenge", {"ref": "lamp", "cmd": "c", "ttl_ms": 5}),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": 1}),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": 1, "dry": False}),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": 1, "dry": True, "ttl_ms": 0}),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": 1, "dry": True, "auth": "0" * 32}),
    ("write", {"ref": "lamp", "args": [], "cmd": "c", "rev": 1, "dry": True}),
    ("write", {"ref": "lamp", "args": {"a": 1.5}, "cmd": "c", "rev": 1, "dry": True}),
    ("write", {"ref": "lamp", "args": {"a": 1 << 31}, "cmd": "c", "rev": 1, "dry": True}),
    ("write", {"ref": "lamp", "args": {"A": 1}, "cmd": "c", "rev": 1, "dry": True}),
    ("write", {"ref": "lamp", "args": {"a": "two words"}, "cmd": "c", "rev": 1, "dry": True}),
    (
        "write",
        {"ref": "lamp", "args": {f"a{i}": 1 for i in range(9)}, "cmd": "c", "rev": 1, "dry": True},
    ),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": -1, "dry": True}),
    (
        "write",
        {
            "ref": "lamp",
            "args": {},
            "cmd": "c",
            "rev": 1,
            "adm": {"nonce": "0" * 16},
            "auth": "0" * 32,
        },
    ),
    ("write", {"ref": "lamp", "args": {}, "cmd": "c", "rev": 1, "adm": [], "auth": "0" * 32}),
    (
        "renew",
        {"ref": "glow", "cmd": "c", "rev": 1, "adm": {"nonce": "0" * 16, "end": 1}, "auth": "0"},
    ),
    ("renew", {"ref": "glow", "cmd": "c", "rev": 1, "adm": {"nonce": "0" * 16, "end": 1}}),
    ("renew", {"ref": "glow", "cmd": "c", "rev": 1, "adm": {}, "tag": "0" * 32}),
]


@pytest.mark.parametrize(("method", "params"), BAD_PARAMS)
def test_bad_params(method: str, params: dict[str, Any]) -> None:
    assert session().call(method, params) == {"code": -32602, "message": "invalid params"}


def test_pairing_window() -> None:
    gateway = Gateway(SimPort(Clock()))
    good = {"v": "nm05", "thing": THING, "s": SECRET.hex()}
    assert gateway.ask(None, 0, "pair", good)["error"]["data"]["reason"] == "denied"
    gateway.port.node.open_window()
    assert gateway.ask(None, 0, "describe", {})["result"]["window_ms"] == 60000
    assert gateway.ask(None, 0, "pair", {**good, "v": "nm04"})["error"]["code"] == -32602
    assert gateway.ask(None, 0, "pair", {**good, "s": "00"})["error"]["code"] == -32602
    assert gateway.ask(None, 0, "pair", {"v": "nm05"})["error"]["code"] == -32602
    wrong = {**good, "thing": "urn:nm:thing:0000000000000000"}
    assert gateway.ask(None, 0, "pair", wrong)["error"]["code"] == -32602
    assert gateway.ask(None, 0, "describe", {})["result"]["paired"] is False
    gateway.port.clock.ms += 60000
    assert gateway.ask(None, 0, "pair", good)["error"]["data"]["field"] == "window"
    assert gateway.pair()["result"]["thing"] == THING
    gateway.port.node.open_window()
    assert gateway.ask(None, 0, "pair", good)["error"]["data"]["reason"] == "denied"
    assert gateway.port.node.local_stop("lamp", True) == []


def test_hello_is_checked_and_pending() -> None:
    gateway = Gateway(SimPort(Clock()))
    gateway.pair()
    good = {"v": "nm05", "thing": THING, "ng": "a0" * 16, "rx": 8192}
    for change in ({"v": "nm04"}, {"thing": "urn:nm:thing:" + "0" * 16}, {"ng": "a0"}, {"rx": 10}):
        assert gateway.ask(LINK, 0, "hello", {**good, **change})["error"]["code"] == -32602
    assert gateway.ask(LINK, 0, "hello", {"v": "nm05"})["error"]["code"] == -32602
    assert gateway.exchange(encode_frame(bytes(32), 0, b"{}")) == []
    gateway.hello()
    old = gateway.keys
    assert old is not None
    assert gateway.call("health", {})["rev"] == 1
    gateway.hello()
    assert gateway.keys is not None
    assert gateway.exchange(encode_frame(gateway.keys.g2d, 2, b"{}")) == []
    assert gateway.exchange(encode_frame(old.g2d, 1, b"{}")) == []
    assert len(gateway.exchange(encode_frame(old.g2d, 2, b"{}"))) == 1


def test_reads() -> None:
    gateway = session()
    gateway.port.plant.button = True
    pack = gateway.call("read", {"refs": ["button", "cover", "soil_raw"]})["pack"]
    assert pack == [
        {"n": "button", "vb": True},
        {"n": "cover", "vs": "closed"},
        {"n": "soil_raw", "v": 24718},
    ]
    refused = gateway.call("read", {"refs": ["lamp"]})
    assert (refused["reason"], refused["value"]) == ("unsupported", "lamp")
    assert gateway.call("read", {"handle": "ev:abcd", "part": 0})["field"] == "handle"
    gateway.port.plant.cover = "ajar"
    assert gateway.call("health", {})["interlocks"] == {"cover": "unknown"}
    assert (
        gateway.call("challenge", {"ref": "soil_raw", "cmd": "c", "ttl_ms": 5, "an": "0" * 16})[
            "reason"
        ]
        == "unsupported"
    )


def dry(gateway: Gateway, ref: str, args: dict[str, Any], **more: Any) -> Any:
    rev = gateway.call("health", {})["rev"]
    return gateway.call(
        "write", {"ref": ref, "args": args, "cmd": "dry", "rev": rev, "dry": True, **more}
    )


@pytest.mark.parametrize(
    ("ref", "args", "reason", "field", "bound"),
    [
        ("oled", {"for_ms": 5}, "bad_unit", "msg", None),
        ("oled", {"msg": 5, "for_ms": 5}, "bad_unit", "msg", None),
        (
            "oled",
            {"msg": "hello", "for_ms": 5},
            "out_of_range",
            "msg",
            ["ok", "water_me", "probe_out"],
        ),
        ("lamp", {"for_ms": True}, "bad_unit", "for_ms", None),
        ("lamp", {"for_ms": 0}, "out_of_range", "for_ms", 1),
        ("glow", {"on": 1}, "bad_unit", "on", None),
        ("glow", {}, "bad_unit", "on", None),
        ("dimmer", {"level_pct": -1}, "out_of_range", "level_pct", 0),
    ],
)
def test_the_sheet_refuses(
    ref: str, args: dict[str, Any], reason: str, field: str, bound: Any
) -> None:
    refused = dry(session(), ref, args)
    assert (refused["reason"], refused["field"], refused.get("bound")) == (reason, field, bound)
    assert refused["dry"] is True


def test_a_sheet_without_the_usual_members() -> None:
    manifest = json.loads(MANIFEST)
    lamp = manifest["actions"]["lamp"]
    del lamp["nm:limits"]["max_on_ms"], lamp["input"]["required"]
    del lamp["input"]["properties"]["for_ms"]["maximum"]
    del manifest["actions"]["glow"]["nm:limits"]["on_ms_per_min"]
    store = Memory()
    store.save({"s": SECRET.hex()})
    port = SimPort(Clock(), store)
    port.node = core.Node(json.dumps(manifest).encode(), FW, Plant(), port.clock, store, port.rand)
    gateway = Gateway(port)
    gateway.hello()
    assert dry(gateway, "lamp", {})["field"] == "for_ms"
    refused = dry(gateway, "lamp", {"for_ms": 700})
    assert (refused["reason"], refused["field"], refused["bound"]) == (
        "out_of_range",
        "for_ms",
        600,
    )
    assert dry(gateway, "lamp", {"for_ms": 600}) == {"cmd": "dry", "dry": True}
    assert "left" not in gateway.write("glow", {"on": True}, "h1", 1000)
    assert gateway.renew("glow", "h1", 1500) == {"cmd": "h1", "lease_end": 101500}


def test_stop_ends_a_hold_and_a_pulse() -> None:
    gateway = session()
    assert gateway.write("glow", {"on": True}, "h1")["state"] == "running"
    assert gateway.write("lamp", {"for_ms": 400}, "c1", 600)["state"] == "running"
    assert gateway.write("oled", {"msg": "ok", "for_ms": 400}, "o1", 600)["state"] == "running"
    stopped = gateway.call("stop", {"scope": "all", "cmd": "s1"})
    assert stopped == {"cmd": "s1", "latched": True, "state": "safe", "basis": "reported", "rev": 5}
    assert [(e["kind"], e["cmd"], e["state"], e["why"]) for e in gateway.events] == [
        ("command", "c1", "cancelled", "stop"),
        ("lease", "h1", "cancelled", "stop"),
        ("command", "o1", "cancelled", "stop"),
    ]
    assert gateway.port.plant.outputs == {"lamp": None, "glow": None, "oled": None, "dimmer": None}
    health = gateway.call("health", {})
    assert (health["latched"], health["leases"]) == (["dimmer", "glow", "lamp", "oled"], [])
    assert gateway.admit("glow", "h2")["reason"] == "stop_latched"
    assert gateway.call("read", {"cmd": "h1"})["state"] == "cancelled"
    gateway.port.reboot()
    gateway.hello()
    assert len(gateway.call("health", {})["latched"]) == 4
    gateway.port.node.wipe()
    assert gateway.port.store.load()["latched"] == ["lamp", "glow", "oled", "dimmer"]
    assert gateway.port.store.load()["s"] is None


def test_a_wipe_and_re_pair_keep_what_was_spent() -> None:
    gateway = session()
    assert gateway.write("lamp", {"for_ms": 400}, "c1", 600)["state"] == "running"
    left = gateway.call("health", {})["left"]
    assert left["lamp"] == {core.BUDGET: 600}
    gateway.port.node.wipe()
    assert gateway.port.node.s is None
    assert gateway.pair()["result"]["thing"] == THING
    gateway.hello()
    assert gateway.call("health", {})["left"] == left
    assert gateway.write("lamp", {"for_ms": 500}, "c2", 600)["state"] == "running"
    refused = gateway.write("lamp", {"for_ms": 200}, "c3", 600)
    assert (refused["reason"], refused["bound"]) == ("over_budget", 100)


def test_a_repeated_local_stop_and_reset() -> None:
    gateway = session()
    for latched in (True, True, False, False):
        lines = gateway.port.node.local_stop("lamp", latched)
        gateway.take([parse_frame(line) for line in lines])
    assert [e["rev"] for e in gateway.events] == [2, 3, 4, 5]
    assert gateway.call("health", {})["latched"] == []


def test_retries_and_dry_runs_of_a_recorded_cmd() -> None:
    gateway = session()
    first = gateway.write("glow", {"on": True}, "h1")
    rev = first["rev"]
    again = {"ref": "glow", "args": {"on": True}, "cmd": "h1", "rev": rev, "dry": True}
    assert gateway.call("write", again) == {**first, "dup": True}
    assert gateway.call("write", {**again, "ref": "lamp"})["reason"] == "command_conflict"
    assert gateway.call("read", {"cmd": "h1"}) == {
        "cmd": "h1",
        "state": "running",
        "basis": "reported",
    }
    off = gateway.write("glow", {"on": False}, "h2")
    assert off["state"] == "completed"
    done = {"ref": "glow", "args": {"on": False}, "cmd": "h2", "rev": rev, "dry": True}
    assert gateway.call("write", done) == {**off, "dup": True}
    assert gateway.write("glow", {"on": False}, "h3")["state"] == "completed"


def test_a_full_table_of_running_commands() -> None:
    gateway = session()
    gateway.port.node.cmds = 1
    assert gateway.write("glow", {"on": True}, "h1", 1500)["state"] == "running"
    refused = gateway.write("lamp", {"for_ms": 100}, "c1", 600)
    assert (refused["reason"], refused["field"], refused["retry_after_ms"]) == ("busy", "cmd", 1500)
    assert gateway.write("glow", {"on": True}, "h2", 1000)["field"] == "cmd"
    gateway.port.node.cmds = 2
    assert gateway.write("dimmer", {"level_pct": 5}, "d1", 2000)["state"] == "running"
    assert gateway.write("lamp", {"for_ms": 100}, "c1", 600)["retry_after_ms"] == 1500
    gateway.port.node.cmds = 1
    gateway.port.clock.ms += 1500
    gateway.poll()
    assert gateway.events[0]["why"] == "lease_expired"
    assert gateway.write("lamp", {"for_ms": 100}, "c2", 600)["state"] == "running"
    assert gateway.call("read", {"cmd": "h1"})["state"] == "unknown"


def test_renewals_a_node_refuses() -> None:
    gateway = session()
    assert gateway.renew("glow", "h0", 500)["field"] == "cmd"
    gateway.write("glow", {"on": True}, "h1", 1000)
    assert gateway.renew("glow", "h1", 1500, rev=1)["reason"] == "stale_revision"
    late = gateway.renew("glow", "h1", 800)
    assert (late["reason"], late["field"], late["bound"]) == ("out_of_range", "adm.end", 101000)
    assert (
        gateway.renew("glow", "h1", 1500, adm={"nonce": "0" * 16, "end": 101500})["field"]
        == "adm.nonce"
    )


def test_an_open_interlock_ends_a_hold() -> None:
    gateway = session()
    gateway.write("dimmer", {"level_pct": 40}, "d1", 1000)
    gateway.port.plant.cover = "open"
    assert gateway.renew("dimmer", "d1", 1500)["field"] == "cmd"
    assert [(e["cmd"], e["why"], e["rev"]) for e in gateway.events] == [("d1", "interlock", 3)]
    assert gateway.port.plant.outputs["dimmer"] is None


def test_inhibited_until_one_period_after_boot() -> None:
    gateway = session(at=59000)
    refused = dry(gateway, "lamp", {"for_ms": 100})
    assert (refused["reason"], refused["field"], refused["retry_after_ms"]) == (
        "inhibited",
        "budget_lost",
        1000,
    )
    assert refused["dry"] is True
    gateway.port.clock.ms = 60000
    assert dry(gateway, "lamp", {"for_ms": 100}) == {"cmd": "dry", "dry": True}


def test_a_hold_past_its_deadline_and_a_level_dry_run() -> None:
    gateway = session()
    c = gateway.admit("glow", "h1", 100)
    gateway.port.clock.ms += 100
    late = gateway.call(
        "write",
        {
            "ref": "glow",
            "args": {"on": True},
            "cmd": "h1",
            "rev": c["rev"],
            "adm": {"nonce": c["nonce"], "end": c["end"]},
            "auth": "0" * 32,
        },
    )
    assert late["reason"] == "auth_failed"
    assert dry(gateway, "dimmer", {"level_pct": 0}) == {"cmd": "dry", "dry": True}
    assert dry(gateway, "dimmer", {"level_pct": 10}, ttl_ms=9000) == {"cmd": "dry", "dry": True}


def test_real_clock_and_file_store(tmp_path: Path) -> None:
    clock = RealClock(5000)
    assert 5000 <= clock() < 6000
    clock.restart()
    assert clock() < 1000
    store = FileStore(tmp_path / "state.json")
    assert store.load() == {}
    SimPort(clock, store)
    assert FileStore(tmp_path / "state.json").load() == {"boot": 1, "s": None, "latched": []}


def test_the_file_store_keeps_s_in_a_file_only_its_owner_can_read(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = FileStore(path)
    store.save({"boot": 1, "s": SECRET.hex(), "latched": []})
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)  # a file an older build left open to other accounts
    store.save({"boot": 2, "s": SECRET.hex(), "latched": []})
    assert path.stat().st_mode & 0o777 == 0o600
    assert store.load()["boot"] == 2
    assert [entry.name for entry in tmp_path.iterdir()] == ["state.json"]


def test_nm_sim_answers_a_probe_on_stdio() -> None:
    probe = encode_frame(None, 0, b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}')
    command = [sys.executable, "-m", "neuromast.sim.cli", "--window", "--tick", "70000"]
    done = subprocess.run(command, input=probe, capture_output=True, timeout=20, check=True)
    result = json.loads(parse_frame(done.stdout).body)["result"]
    assert (result["paired"], result["model"]) == (False, "nm-sim-plant@1.0.0")
    assert 0 < result["window_ms"] <= 60000


def test_manifest_refs_keep_source_order_with_spaces_and_nested_keys() -> None:
    text = '{"title" : "t", "properties" : {"b" : {"x": 1}, "a": {}}, "actions": {"z" :{}}}'
    assert core._manifest_refs(text) == (["b", "a"], ["z"])
