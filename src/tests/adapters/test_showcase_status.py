"""Verify scripted status through the read-only NM05 surface and the fact journal."""

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest

from neuromast.adapters import p1s
from neuromast.adapters.config import Obj, decode, encode, validator
from neuromast.adapters.showcase_status import P1SStatusReplay, ShellyStatusReplay
from neuromast.adapters.stdio import Node, Refusal

THING = "urn:nm:thing:0000000000000001"
EXAMPLE = Path(__file__).resolve().parents[2] / "examples/plant-bookcase/status-replay.py"


def test_status_replay_recipe_keeps_native_errors_and_age() -> None:
    output = subprocess.check_output([sys.executable, str(EXAMPLE)], timeout=30)
    records = [decode(line) for line in output.splitlines()]
    assert len(records) == 12 and all(r["evidence"] == "scripted replay" for r in records)
    for offset, names in [(0, ("output", "apower")), (1, ("job_state",))]:
        idle, running, timed_out, fault, disconnected, recovered = records[offset::2]
        snapshots = [
            {f["fact"]: f for f in cast(list[Obj], row["facts"])}
            for row in (idle, running, timed_out, fault, disconnected, recovered)
        ]
        for name in names:
            first, active, stale, failed, unknown, new = [row[name] for row in snapshots]
            assert first["state"] == active["state"] == failed["state"] == new["state"] == "fresh"
            assert stale == active | {"state": "stale"}
            assert unknown["state"] == "unknown" and unknown["why"] == "no_response"
            assert unknown["value"] is None
            assert unknown["last_valid"] == {
                "value": failed["value"],
                "observed": failed["observed"],
            }
            assert "last_valid" not in new and new["observed"] > unknown["observed"]
            assert all(f["simulated"] for row in snapshots for f in row.values())
            assert all(validator("fact").is_valid(f) for row in snapshots for f in row.values())
        assert timed_out["faults"] == ["report_timeout"]
        assert disconnected["faults"] == ["disconnected"] and recovered["faults"] == []
        if offset == 0:
            assert snapshots[1]["output"]["value"] is True
            assert snapshots[1]["apower"]["value"] == 12.5 and snapshots[1]["apower"]["unit"] == "W"
            assert fault["faults"] == ["overpower"]
        else:
            assert fault["faults"] == ["job_failed"]
            assert snapshots[3]["job_state"]["value"] == "FAILED"
            assert snapshots[3]["errors"]["value"] == "42"
            assert snapshots[3]["hms"]["value"] == '[{"attr":7,"code":42}]'


@pytest.mark.parametrize(
    ("report", "expected", "faults"),
    [
        (
            {"id": 0, "output": False, "apower": 0, "voltage": 230},
            {"pack": [{"n": "output", "vb": False}, {"n": "apower", "u": "W", "v": 0}]},
            [],
        ),
        (
            {"id": 0, "output": False, "apower": False, "errors": ["overtemp"]},
            {
                "pack": [{"n": "output", "vb": False}],
                "unknown": [{"n": "apower", "why": "no_response"}],
            },
            ["overtemp"],
        ),
        (
            {"id": 1, "output": True, "apower": 12},
            {
                "pack": [],
                "unknown": [{"n": "output", "why": "fault"}, {"n": "apower", "why": "fault"}],
            },
            ["invalid_report"],
        ),
    ],
)
def test_shelly_allows_only_status_facts(report: Obj, expected: Obj, faults: list[str]) -> None:
    gets: list[str] = []

    def get(path: str) -> Obj:
        gets.append(path)
        return report

    node = ShellyStatusReplay(THING, get, lambda: 0)
    assert node.samples(["output", "apower"]) == expected
    assert gets == ["/rpc/Switch.GetStatus?id=0"]
    assert node.health()["faults"] == faults


class NoMqtt:
    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        raise AssertionError("unsupported request tried to reach MQTT")


@pytest.mark.parametrize("printer", [False, True], ids=["shelly", "p1s"])
def test_replay_has_no_action_path(printer: bool) -> None:
    def never(_: str) -> Obj:
        raise AssertionError("unsupported request tried to reach Shelly")

    node: Node = (
        P1SStatusReplay(THING, NoMqtt(), lambda: 0)
        if printer
        else ShellyStatusReplay(THING, never, lambda: 0)
    )
    assert node.install.simulated
    assert node.install.actions == {}
    assert node.dispatch("describe", {}) == {
        "model": node.install.model,
        "fw": node.install.site["fw"],
        "manifest": node.install.site["manifest"],
        "rev": 0,
        "refs": list(node.install.installed["properties"]),
    }
    for method in ("challenge", "write", "renew", "stop"):
        with pytest.raises(Refusal, match="unsupported"):
            node.dispatch(method, {})
    with pytest.raises(Refusal, match="unsupported"):
        node.dispatch("read", {"refs": ["mutating_operation"]})


def test_printer_replay_runs_the_existing_mqtt_client_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = Mock()
    broker.subscribe.return_value = (0, 1)
    broker.publish.return_value.rc = 0
    ok = SimpleNamespace(is_failure=False)
    topic = "device/FIXTURE/report"

    def connect(*_args: object, **_kwargs: object) -> None:
        broker.on_connect(broker, None, None, ok, None)

    reports = iter(
        [(topic, True, "IDLE"), ("device/OTHER/report", False, "IDLE"), (topic, False, "FAILED")]
    )

    def report_loop(*, timeout: float) -> int:
        assert timeout > 0
        if not broker.publish.called:
            broker.on_subscribe(broker, None, 1, [ok], None)
            return 0
        source, retain, state = next(reports)
        status = {"command": "push_status", "gcode_state": state, "print_error": 42}
        broker.on_message(
            broker,
            None,
            SimpleNamespace(topic=source, retain=retain, payload=encode({"print": status})),
        )
        return 0

    broker.connect.side_effect = connect
    broker.loop.side_effect = report_loop
    module = SimpleNamespace(
        Client=Mock(return_value=broker), CallbackAPIVersion=SimpleNamespace(VERSION2=2), MQTTv311=4
    )

    def fixture_import(name: str) -> SimpleNamespace:
        assert name == "paho.mqtt.client"
        return module

    monkeypatch.setattr(p1s, "import_module", fixture_import)
    node = P1SStatusReplay(
        THING, p1s.PahoMqtt("192.168.1.10", "FIXTURE", b"fixture", ""), lambda: 0
    )
    assert node.samples(["job_state", "errors"]) == {
        "pack": [{"n": "job_state", "vs": "FAILED"}, {"n": "errors", "vs": "42"}]
    }
    broker.subscribe.assert_called_once_with(topic)
    broker.disconnect.assert_called_once_with()
    assert broker.publish.call_count == 1
    target, payload = broker.publish.call_args.args
    assert target == "device/FIXTURE/request"
    assert broker.publish.call_args.kwargs == {"qos": 0, "retain": False}
    request = decode(payload)
    assert request == {
        "pushing": {"sequence_id": request["pushing"]["sequence_id"], "command": "pushall"}
    }
