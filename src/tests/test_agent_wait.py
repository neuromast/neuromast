"""Run one-shot agent waits against a staged fleet and a scripted simulator journal."""

import hashlib
import json
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from neuromast import owner
from neuromast.agent.cli import main
from neuromast.fleet import Fleet, Program
from neuromast.fleet.cli import initialize_demo
from neuromast.gateway.attention import Attention
from neuromast.gateway.journal import Journal
from neuromast.gateway.times import system_clock
from neuromast.wiring import JOURNAL, JOURNAL_KEY


def agent_call(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    status = main(list(argv))
    output = capsys.readouterr()
    assert status == 0, output.err
    return json.loads(output.out)


def agent_rejected(capsys: pytest.CaptureFixture[str], *argv: str) -> None:
    assert main(list(argv)) != 0
    output = capsys.readouterr()
    assert not output.out and output.err


def test_only_one_wake_is_outstanding_until_the_exact_id_is_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "fleet"
    plan = initialize_demo(home, run=False)
    state = ["--state", str(tmp_path / "inbox")]
    wait = ["wait", "--home", str(home), *state, "--once"]
    assert agent_call(capsys, "pending", *state) == {"pending": None}
    initial = agent_call(capsys, *wait)
    assert initial["pending"] is None and initial["next_poll_ms"] > 0
    assert agent_call(capsys, *wait)["pending"] is None
    with Fleet(home) as fleet:
        assert fleet.deploy(plan["revision"])["outcome"] == "ok"
        wake = agent_call(capsys, *wait)["pending"]
        assert wake["kind"] == "fleet"
        assert wake["current"] == {
            "active": plan["revision"],
            "health": "healthy",
            "watching": False,
            "condition": None,
        }
        assert "inspect_pot" not in json.dumps(wake)
        fleet.stop()
        delivery = wake["id"]
        wrong = ("0" if delivery[0] != "0" else "1") + delivery[1:]
        agent_rejected(capsys, "ack", *state, wrong)
        assert agent_call(capsys, "pending", *state)["pending"] == wake
        assert agent_call(capsys, *wait)["pending"] == wake
        assert agent_call(capsys, "ack", *state, delivery) == {"accepted": delivery}
        stopped = agent_call(capsys, *wait)["pending"]
        assert stopped["current"]["health"] == "stopped" and stopped["id"] != delivery
        agent_call(capsys, "ack", *state, stopped["id"])
        assert agent_call(capsys, *wait)["pending"] is None


def test_wait_observes_a_watcher_and_only_the_selected_boolean_condition(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "fleet"
    initialize_demo(home, run=False)
    program = Program.model_validate(
        {
            "version": 1,
            "name": "probe",
            "interval_s": 30,
            "steps": {
                "raw": {"op": "read", "device": "pot", "channel": "soil"},
                "dry": {"op": "threshold", "source": "raw", "test": "above", "value": 20000},
            },
        }
    )
    state = ["--state", str(tmp_path / "inbox")]
    wait = ["wait", "--home", str(home), *state, "--once"]
    with Fleet(home) as fleet:
        revision = fleet.plan(program)["revision"]
        assert fleet.deploy(revision)["outcome"] == "ok"
        initial = agent_call(capsys, *wait, "--step", "dry")["pending"]
        assert initial["current"]["condition"] == "true"
        agent_call(capsys, "ack", *state, initial["id"])
        assert agent_call(capsys, *wait, "--step", "dry")["pending"] is None
        agent_rejected(capsys, *wait)  # A different filter needs its own checkpoint.
        with fleet.supervisor():
            pending = agent_call(capsys, *wait, "--step", "dry")["pending"]
            assert pending["current"]["watching"] is True
            assert pending["current"]["condition"] == "true"
            assert set(pending["current"]) == {"active", "condition", "health", "watching"}
            agent_call(capsys, "ack", *state, pending["id"])
            assert fleet.run(revision)["outcome"] == "ok"
            assert agent_call(capsys, *wait, "--step", "dry")["pending"] is None
        left = agent_call(capsys, *wait, "--step", "dry")["pending"]
        assert not left["current"]["watching"]
        agent_call(capsys, "ack", *state, left["id"])
        fleet.stop()
        stopped = agent_call(capsys, *wait, "--step", "dry")["pending"]
        assert stopped["current"]["condition"] == "unknown"


def test_receiver_retains_the_wake_after_a_bad_pin_or_uncertain_reply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "fleet"
    initialize_demo(home, run=False)
    state = ["--state", str(tmp_path / "inbox")]
    wait = ["wait", "--home", str(home), *state, "--once"]
    assert agent_call(capsys, *wait)["pending"] is None
    with Fleet(home) as fleet, fleet.supervisor():
        wake = agent_call(capsys, *wait)["pending"]
    receiver = tmp_path / "test receiver"
    received = tmp_path / "received.json"
    command = [*wait, "--receiver", str(receiver)]

    def install(reply: str) -> str:
        receiver.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            "item = json.load(sys.stdin)\n"
            "Path(__file__).with_name('received.json').write_text(json.dumps(item))\n"
            + reply
            + "\n"
        )
        receiver.chmod(0o700)
        return hashlib.sha256(receiver.read_bytes()).hexdigest()

    good = "print(json.dumps({'accepted': item['id']}))"
    pin = install(good)
    agent_rejected(capsys, *command, "0" * 64)
    assert not received.exists()
    for reply in (
        "print(json.dumps({'accepted': 'wrong'}))",
        good + "\nprint('{}')",
        good + "\nsys.exit(1)",
    ):
        agent_rejected(capsys, *command, install(reply))
        assert json.loads(received.read_text()) == wake
        assert agent_call(capsys, "pending", *state)["pending"] == wake
    assert install(good) == pin
    assert agent_call(capsys, *command, pin) == {"accepted": wake["id"]}
    assert agent_call(capsys, "pending", *state) == {"pending": None}


def test_simulator_delivers_only_authorized_note_kinds_without_console_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "sim"
    # Give the scripted simulator reader a visible note route, retaining observe-only scope.
    fixture = owner.fixture

    def routed(name: str, thing: str) -> dict[str, Any]:
        record = fixture(name, thing)
        if name == "grant-reader.json":
            record["attention"]["routes"] = [record["route"]]
        return record

    monkeypatch.setattr(owner, "fixture", routed)
    owner.setup(home)
    state = ["--state", str(tmp_path / "inbox")]
    wait = ["wait", "--sim-home", str(home), *state, "--once"]
    assert agent_call(capsys, *wait)["pending"] is None
    key = bytes.fromhex((home / JOURNAL_KEY).read_text())
    with closing(Journal(home / JOURNAL, key, system_clock)) as journal:
        attention = Attention(journal, system_clock)
        attention.approval_needed("other", "private", "route:other")
        attention.approval_needed("visible", "private", "route:second-host")
    pending = agent_call(capsys, *wait)["pending"]
    assert pending["kind"] == "notes" and pending["kinds"] == ["approval_needed"]
    assert "private" not in json.dumps(pending)
    agent_call(capsys, "ack", *state, pending["id"])
    assert agent_call(capsys, *wait)["pending"] is None
