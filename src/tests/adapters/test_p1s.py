"""Exercise a printer through native MQTT reports, acknowledgements and a simulated gate."""

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from neuromast.adapters import p1s
from neuromast.adapters.config import FIXTURES, Installation, Obj, canonical, decode, digest, encode
from neuromast.adapters.instrument import Instrument, Journal
from neuromast.adapters.p1s import INTERFACE, P1S, PahoMqtt, PrinterAdapter, load_printer
from neuromast.adapters.simulators import PRINTER, installation
from neuromast.adapters.stdio import Refusal


class FakeMqtt:
    def __init__(self) -> None:
        self.status: Obj = {
            "command": "push_status",
            "gcode_state": "RUNNING",
            "subtask_id": "R009",
            "nozzle_temper": 220.5,
            "bed_temper": 65.5,
            "mc_percent": 19,
            "stg_cur": 3,
            "print_error": 0,
            "hms": [{"attr": 7, "code": 42}],
        }
        self.sent: list[Obj] = []
        self.offline = False
        self.reason = ""

    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        before_publish()
        if self.offline:
            raise OSError
        self.sent.append(payload)
        group = next(iter(payload))
        req = payload[group]
        if group == "pushing":
            assert req["command"] == "pushall"
            reply: Obj = {"print": self.status.copy()}
        else:
            assert (group, req["command"]) in {
                ("print", "pause"),
                ("print", "stop"),
                ("system", "ledctrl"),
            }
            ack = {**req, "result": "fail" if self.reason else "success", "reason": self.reason}
            assert not accepts({group: {**ack, "sequence_id": "old"}})
            if group == "system" and not self.reason:
                self.status["lights_report"] = [{"node": req["led_node"], "mode": req["led_mode"]}]
            reply = {group: ack}
        assert accepts(reply)
        return reply


def commissioned() -> Installation:
    # Synthetic owner records exist only inside this fake test installation.
    install = installation(PRINTER)
    install.simulated = False
    install.installed["version"]["model"] = "fake-test-p1s@0.1.0"
    install.site["fw"] = digest(b"fake test firmware")
    action = install.actions["print"]
    action["nm:admit"] = "gate"
    light: Obj = {
        "nm:type": "pulse",
        "nm:safe": "off",
        "nm:admit": "submit",
        "nm:stop": "lamp",
        "nm:limits": {"max_window_ms": 3000, "max_on_ms": 500, "apply_ms": 20, "settle_ms": 1},
        "nm:site": {"class": "benign", "qual": {}, "direction": {"pulse": "away"}},
    }
    install.actions["chamber_light"] = light
    install.config.ops["chamber_light"] = ["pulse", "off"]
    for ref, op in (
        ("print", "pause"),
        ("print", "cancel"),
        ("chamber_light", "pulse"),
        ("chamber_light", "off"),
    ):
        cap = install.actions[ref]
        template = decode((FIXTURES / "records/qual-p1s-pause.json").read_bytes())
        del template["id"]
        rec: Obj = {
            **template,
            "ref": ref,
            "op": op,
            "fw": install.site["fw"],
            "model": install.model,
            "interface": INTERFACE,
            "admit": cap["nm:admit"],
            "class": cap["nm:site"]["class"],
            "direction": "towards" if op == "off" else cap["nm:site"]["direction"][op],
            "mode": "bench-measured",
            "owner_present": True,
            "apply_ms": cap["nm:limits"]["apply_ms"],
        }
        rec["late_apply"]["enforced_by"] = "final_gate" if ref == "print" else "observed_only"
        key = "qual:" + hashlib.sha256(canonical(rec)).hexdigest()[:16]
        cap["nm:site"]["qual"][op] = key
        install.records[key] = {"id": key, **rec}
    return install


def test_real_entry_reads_status_only(tmp_path: Path) -> None:
    reader, writer = os.pipe()
    with os.fdopen(writer, "wb") as f:
        f.write(b"test")
    path = tmp_path / "config.json"
    path.write_bytes(
        encode(
            {
                "thing": "urn:nm:thing:0000000000000001",
                "launched_by": "driver_host",
                "config": {
                    "address": "192.168.1.10",
                    "serial": "FAKE",
                    "ca_file": "",
                    "access_code": {"secret_fd": reader},
                },
            }
        )
    )
    install = load_printer(path)
    fake = FakeMqtt()
    journal = Journal(":memory:")
    adapter = PrinterAdapter(install, fake, journal)
    refs = list(install.installed["properties"])
    pack = {r["n"]: r for r in adapter.read({"refs": refs})["pack"]}
    assert set(pack) == set(refs)
    assert pack["nozzle_temp"]["v"] == 220.5 and pack["bed_temp"]["u"] == "Cel"
    assert pack["progress"]["v"] == 19 and pack["stage"]["vs"] == "3"
    assert pack["job"]["vs"] == "R009" and pack["hms"]["vs"] == '[{"attr":7,"code":42}]'
    del fake.status["bed_temper"]
    assert adapter.read({"refs": ["bed_temp"]})["unknown"][0]["why"] == "no_response"
    fake.status.update(nozzle_temper=True, bed_temper="NaN", mc_percent="not numeric")
    assert not adapter.read({"refs": ["nozzle_temp", "bed_temp", "progress"]})["pack"]
    fake.offline = True
    assert not adapter.read({"refs": refs})["pack"]
    with pytest.raises(Refusal):
        adapter.dispatch("stop", {"scope": "all", "cmd": "stop"})
    assert all("pushing" in m for m in fake.sent)
    journal.db.close()


class Gate:
    def __init__(self) -> None:
        self.armed: list[tuple[str, str, str | None, int]] = []

    def arm(self, ref: str, op: str, job: str | None, end: int) -> bool:
        self.armed.append((ref, op, job, end))
        return True


def test_qualified_pause_needs_gate_and_later_native_status() -> None:
    install, fake, gate = commissioned(), FakeMqtt(), Gate()
    journal = Journal(":memory:")
    adapter = PrinterAdapter(install, fake, journal, gate=gate)
    cmd = "pause-job"
    adm = adapter.dispatch("challenge", {"ref": "print", "cmd": cmd, "ttl_ms": 3000})
    assert adm
    request: Obj = {
        "ref": "print",
        "args": {"op": "pause", "job": "R009"},
        "cmd": cmd,
        "rev": 0,
        "adm": {"nonce": adm["nonce"], "end": adm["end"]},
    }
    stock = P1S(fake, install, lambda: 1)
    with pytest.raises(Refusal, match="unavailable"):
        stock.submit("print", "pause", request["args"], "R009", cmd, 3000)
    ack = adapter.dispatch("write", request)
    assert ack and ack["state"] == "accepted"
    assert fake.sent[-1] == {"print": {"command": "pause", "sequence_id": cmd}}
    assert gate.armed == [("print", "pause", "R009", adm["end"])]
    assert adapter.read({"cmd": cmd})["state"] == "accepted"
    fake.status["gcode_state"] = "PAUSE"
    assert adapter.read({"cmd": cmd})["state"] == "completed"
    assert adapter.notifications[-1]["params"]["rb"][2]["v"] == 220.5
    journal.db.close()


@pytest.mark.parametrize("op", ["start", "resume", "heat", "gcode_line", "move", "upgrade"])
def test_no_passthrough_even_with_config_permission(op: str) -> None:
    fake, install = FakeMqtt(), commissioned()
    install.config.ops["print"].append(op)
    printer = P1S(fake, install, lambda: 100)
    with pytest.raises(Refusal):
        printer.submit("print", op, {"op": op}, "R009", None, 2000)
    assert not fake.sent


def test_light_deadline_stop_and_native_refusal() -> None:
    fake, install = FakeMqtt(), commissioned()
    printer = P1S(fake, install, lambda: 100)
    with pytest.raises(Refusal, match="expired"):
        printer.submit("chamber_light", "pulse", {"for_ms": 200}, None, None, 300)
    printer.submit("chamber_light", "pulse", {"for_ms": 200}, None, None, 900)
    assert fake.sent[-1]["system"]["led_node"] == "chamber_light"
    assert fake.sent[-1]["system"]["loop_times"] == 1
    assert printer.stop("printer", "stop")["state"] == "stopping"
    assert fake.sent[-1]["print"]["command"] == "stop"
    fake.reason = "interlock active"
    stopped = printer.stop("printer", "stop2")
    assert stopped["state"] == "not_reached"
    assert stopped["native"]["native"]["text"] == "interlock active"
    install.records.clear()
    count = len(fake.sent)
    assert printer.stop("printer", "stop3")["state"] == "not_reached"
    with pytest.raises(Refusal):
        printer.submit("chamber_light", "pulse", {"for_ms": 100}, None, None, 900)
    assert len(fake.sent) == count


@pytest.mark.parametrize("scope", ["lamp", "all"])
def test_stop_latches_the_domain_and_turns_off_an_active_light(scope: str) -> None:
    fake, install = FakeMqtt(), commissioned()
    journal = Journal(":memory:")
    adapter = PrinterAdapter(install, fake, journal)
    try:
        adm = adapter.dispatch(
            "challenge", {"ref": "chamber_light", "cmd": "light", "ttl_ms": 2000}
        )
        assert adm
        pulse = adapter.dispatch(
            "write",
            {
                "ref": "chamber_light",
                "cmd": "light",
                "args": {"for_ms": 200},
                "rev": adm["rev"],
                "adm": {"nonce": adm["nonce"], "end": adm["end"]},
            },
        )
        assert pulse and pulse["state"] == "accepted"
        assert fake.sent[-1]["system"]["led_mode"] == "flashing"

        fake.sent.clear()
        stopped = adapter.dispatch("stop", {"scope": scope, "cmd": "stop"})
        assert stopped and stopped["latched"] and stopped["state"] == "stopping"
        expected = {"lamp", "printer"} if scope == "all" else {"lamp"}
        assert set(adapter.health()["latched"]) == expected
        assert any(
            sent.get("system", {}).get("led_mode") == "off"
            and sent["system"]["led_node"] == "chamber_light"
            for sent in fake.sent
        )
        assert fake.status["lights_report"] == [{"node": "chamber_light", "mode": "off"}]
        assert any(sent.get("print", {}).get("command") == "stop" for sent in fake.sent) == (
            scope == "all"
        )
        with pytest.raises(Refusal, match="stop_latched"):
            adapter.dispatch("challenge", {"ref": "chamber_light", "cmd": "next", "ttl_ms": 2000})
    finally:
        journal.db.close()


def test_light_pulse_requires_a_qualified_off_operation() -> None:
    fake, install = FakeMqtt(), commissioned()
    install.config.ops["chamber_light"].remove("off")
    printer = P1S(fake, install, lambda: 100)
    with pytest.raises(Refusal, match="unavailable"):
        printer.submit("chamber_light", "pulse", {"for_ms": 100}, None, None, 900)
    journal = Journal(":memory:")
    try:
        adapter = PrinterAdapter(install, fake, journal)
        with pytest.raises(Refusal, match="unavailable"):
            adapter.dispatch("challenge", {"ref": "chamber_light", "cmd": "light", "ttl_ms": 2000})
        stopped = adapter.dispatch("stop", {"scope": "lamp", "cmd": "stop"})
        assert stopped and stopped["latched"] and stopped["state"] == "not_reached"
    finally:
        journal.db.close()
    assert not fake.sent


def test_stop_all_attempts_the_light_when_print_cancel_is_unavailable() -> None:
    fake, install = FakeMqtt(), commissioned()
    install.config.ops["print"].remove("cancel")
    journal = Journal(":memory:")
    adapter = PrinterAdapter(install, fake, journal)
    try:
        stopped = adapter.dispatch("stop", {"scope": "all", "cmd": "stop"})
        assert stopped and stopped["latched"] and stopped["state"] == "not_reached"
        assert set(adapter.health()["latched"]) == {"lamp", "printer"}
        assert len(fake.sent) == 1 and fake.sent[0]["system"]["led_mode"] == "off"
    finally:
        journal.db.close()


def test_stop_all_survives_bad_mqtt_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Obj] = []

    def client(*_args: object, **_kwargs: object) -> Mock:
        broker = Mock()
        ok = SimpleNamespace(is_failure=False)
        broker.subscribe.return_value = (0, 1)
        broker.publish.return_value.rc = 0

        def loop(*, timeout: float) -> int:
            assert timeout > 0
            if not broker.publish.called:
                broker.on_connect(broker, None, None, ok, None)
                broker.on_subscribe(broker, None, 1, [ok], None)
                return 0
            request = decode(broker.publish.call_args.args[1])
            sent.append(request)
            group, fields = next(iter(request.items()))
            # Both malformed payloads are simulated as unsolicited printer reports.
            deep = b'{"print":{"hms":' + b"[" * 10000 + b"0" + b"]" * 10000 + b"}}"
            for payload in (b'{"print":', deep, encode({group: fields | {"result": "success"}})):
                message = SimpleNamespace(topic="device/FAKE/report", retain=False, payload=payload)
                broker.on_message(broker, None, message)
            return 0

        broker.loop.side_effect = loop
        return broker

    module = SimpleNamespace(
        Client=client, CallbackAPIVersion=SimpleNamespace(VERSION2=2), MQTTv311=4
    )
    monkeypatch.setattr(p1s, "import_module", Mock(return_value=module))
    install = commissioned()
    journal = Journal(":memory:")
    try:
        adapter = PrinterAdapter(install, PahoMqtt("192.168.2.10", "FAKE", b"test", ""), journal)

        def exchange(method: str, params: Obj) -> Obj:
            request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            (reply,) = adapter.exchange(encode(request) + b"\n")
            return decode(reply)["result"]

        exchange("hello", {"v": "nm05", "thing": install.config.thing, "rx": 65536})
        stopped = exchange("stop", {"scope": "all", "cmd": "stop"})
        assert stopped["latched"] and stopped["state"] == "stopping"
        assert sent[0]["print"]["command"] == "stop"
        assert sent[1]["system"]["led_mode"] == "off"
        assert set(exchange("health", {})["latched"]) == {"lamp", "printer"}
    finally:
        journal.db.close()


def test_mqtt_rejects_non_lan_address_and_topic_wildcards() -> None:
    with pytest.raises(ValueError):
        PahoMqtt("8.8.8.8", "FAKE", b"test", "")
    with pytest.raises(ValueError):
        PahoMqtt("192.168.2.10", "+", b"test", "")


def test_light_completion_requires_native_readback() -> None:
    fake = FakeMqtt()
    journal = Journal(":memory:")
    now = 1000  # Simulated milliseconds since adapter boot.
    adapter = PrinterAdapter(commissioned(), fake, journal, clock=lambda: now)
    adm = adapter.dispatch("challenge", {"ref": "chamber_light", "cmd": "light", "ttl_ms": 2000})
    assert adm
    write: Obj = {
        "ref": "chamber_light",
        "args": {"for_ms": 100},
        "cmd": "light",
        "rev": 0,
        "adm": {"nonce": adm["nonce"], "end": adm["end"]},
    }
    assert adapter.dispatch("write", write)
    # Off inside the pulse's window (apply 20 + 100 + settle 1 ms) may be before its onset.
    for mode, expected in [("off", "accepted"), ("flashing", "running"), ("off", "completed")]:
        fake.status["lights_report"] = [{"node": "chamber_light", "mode": mode}]
        assert adapter.read({"cmd": "light"})["state"] == expected
    assert adapter.read({"cmd": "light"})["basis"] == "native"
    now = 1121  # Off once the whole window has passed settles a flash that was never seen.
    adm = adapter.dispatch("challenge", {"ref": "chamber_light", "cmd": "unseen", "ttl_ms": 2000})
    assert adm
    write |= {"cmd": "unseen", "rev": adm["rev"], "adm": {"nonce": adm["nonce"], "end": adm["end"]}}
    assert adapter.dispatch("write", write)
    fake.status["lights_report"] = [{"node": "chamber_light", "mode": "off"}]
    assert adapter.read({"cmd": "unseen"})["state"] == "accepted"
    now = 1242
    settled = adapter.read({"cmd": "unseen"})
    assert (settled["state"], settled["basis"]) == ("completed", "reported")
    journal.db.close()


def test_light_pulse_enforces_minute_budget(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    fake, install = FakeMqtt(), commissioned()
    ref = "chamber_light"
    budget = "on_ms_per_min"
    install.actions[ref]["nm:limits"][budget] = 400
    path = tmp_path / "journal.sqlite3"

    def open_journal() -> Journal:
        journal = Journal(path)
        request.addfinalizer(journal.db.close)
        return journal

    journal = open_journal()
    now = 60000  # Simulated milliseconds since adapter boot.

    def clock() -> int:
        return now

    adapter = Instrument(install, P1S(fake, install, clock), journal, clock=clock, cmds=1)

    def write_request(cmd: str) -> Obj:
        adm = adapter.dispatch("challenge", {"ref": ref, "cmd": cmd, "ttl_ms": 500})
        assert adm
        return {
            "ref": ref,
            "cmd": cmd,
            "args": {"for_ms": 200},
            "rev": adm["rev"],
            "adm": {"nonce": adm["nonce"], "end": adm["end"]},
        }

    def pulse(write: Obj) -> None:
        result = adapter.dispatch("write", write)
        assert result and result["state"] == "accepted"
        adapter.event(write["cmd"], "completed", now, {})

    first = write_request("first")
    assert adapter.dispatch("write", first | {"dry": True}) == {"cmd": "first", "dry": True}
    pulse(first)
    duplicate = adapter.dispatch("write", first)
    assert duplicate and duplicate["dup"]
    now = 60500
    pulse(write_request("second"))  # Evicting a finished command must preserve its charge.
    now = 61000
    third = write_request("third")
    for preview in (True, False):
        with pytest.raises(Refusal, match="over_budget") as refused:
            adapter.dispatch("write", third | {"dry": preview})
        assert refused.value.data == {
            "reason": "over_budget",
            "field": budget,
            "value": 200,
            "unit": "ms",
            "bound": 0,
            "enforcer": "adapter",
            "retry": "later",
            "retry_after_ms": 59000,
        }
    assert len(fake.sent) == 2 and adapter.rev == third["rev"]
    assert adapter.health()["left"] == {ref: {budget: 0}}
    now = 120000
    assert adapter.health()["left"] == {ref: {budget: 400}}
    pulse(write_request("refilled"))
    assert adapter.health()["left"] == {ref: {budget: 200}}
    now = 179900
    pulse(write_request("straddle"))
    assert adapter.health()["left"] == {ref: {budget: 100}}
    now = 180000
    assert adapter.health()["left"] == {ref: {budget: 200}}
    journal.db.close()

    journal = open_journal()
    now = 0
    adapter = Instrument(install, P1S(fake, install, clock), journal, clock=clock)
    assert adapter.health()["left"] == {ref: {budget: 0}}
    assert adapter.health()["inhibited"] == ["budget_lost"]
    with pytest.raises(Refusal, match="inhibited") as refused:
        adapter.dispatch("write", write_request("rebooted"))
    assert refused.value.data["retry_after_ms"] == 60000
    now = 60000
    assert adapter.health()["inhibited"] == []
    assert adapter.health()["left"] == {ref: {budget: 400}}
    pulse(write_request("rebooted"))
