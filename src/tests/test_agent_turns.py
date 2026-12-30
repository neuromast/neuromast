"""A queue acknowledgement can be retried. An uncertain model turn cannot."""

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from neuromast.agent.cli import main
from neuromast.agent.inbox import Checkpoint, NotesWake, identity, latest, locked
from neuromast.agent.turns import serve
from neuromast.agent.wait import wait_fleet
from neuromast.client import Client
from neuromast.fleet import Fleet
from neuromast.fleet.cli import initialize_demo

from .test_agent_wait import agent_call as _call
from .test_agent_wait import agent_rejected as _rejected

SUCCESS = "print(json.dumps({'completed': wake['id']}))"


def runner(tmp_path: Path, reply: str = SUCCESS) -> list[str]:
    program = tmp_path / "turn handler"
    program.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "wake = json.load(sys.stdin)\n"
        "with Path(__file__).with_name('turns').open('a') as out:\n"
        "    out.write(json.dumps(wake) + '\\n')\n" + reply + "\n"
    )
    program.chmod(0o700)
    return [str(program), hashlib.sha256(program.read_bytes()).hexdigest()]


def pending(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[list[str], list[str], str]:
    home = tmp_path / "fleet"
    plan = initialize_demo(home, run=False)
    state = ["--state", str(tmp_path / "inbox")]
    args = [*state, "--home", str(home), "--once"]
    assert _call(capsys, "wait", *args)["pending"] is None
    with Fleet(home) as fleet:
        assert fleet.deploy(plan["revision"])["outcome"] == "ok"
    # Restart after the poll publishes a delivery, before the process can start.
    with locked(tmp_path / "inbox") as inbox:
        inbox.for_turns()
        item = wait_fleet(inbox, home, None, True, None)
    return state, args, item["pending"]["id"]


def test_restart_consumes_pending_turn_once_and_preserves_latest_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state, args, delivery = pending(tmp_path, capsys)
    checkpoint = tmp_path / "inbox" / "state.json"
    old = json.loads(checkpoint.read_text())
    assert old["version"] == 2 and old["turn"] is None
    assert _call(capsys, "receipt", *state) == {"receipt": None, "staged_id": delivery}
    assert latest(checkpoint.parent) is None
    program, pin = runner(tmp_path)
    _rejected(capsys, "run", *args, "--runner", program, "0" * 64)
    assert not (tmp_path / "turns").exists()
    assert json.loads(checkpoint.read_text()) == old
    command = ["run", *args, "--runner", program, pin]
    result = _call(capsys, *command)
    receipt = result["receipt"]
    assert receipt["id"] == delivery and receipt["runner_sha256"] == pin
    assert receipt["outcome"] == "completed"
    assert receipt["finished_ms"] >= receipt["started_ms"] > 0
    assert json.loads(checkpoint.read_text())["version"] == 2
    assert program not in checkpoint.read_text() and "inspect_pot" not in checkpoint.read_text()
    assert result["next_poll_ms"] == 30000
    _rejected(capsys, "pending", *state)
    stamp = checkpoint.stat()
    assert _call(capsys, *command)["receipt"] is None
    assert checkpoint.stat().st_ino == stamp.st_ino
    assert _call(capsys, "receipt", *state) == {"receipt": receipt}
    _rejected(capsys, "wait", *args)
    assert json.loads((tmp_path / "turns").read_text()) == old["pending"]


def test_receipt_reports_an_unstarted_wake_alongside_the_previous_attempt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "inbox"
    state = ["--state", str(directory)]
    source = identity("sim")
    first = NotesWake(id="1" * 32, kinds=["wake"], gap=False, more=True)
    second = NotesWake(id="2" * 32, kinds=["blind"], gap=False, more=False)
    with locked(directory) as inbox:
        inbox.for_turns()
        inbox.save(Checkpoint(source=source, cursor="j1", pending=first))
        inbox.begin("a" * 64)
        previous = inbox.finish(first.id, "completed")
        inbox.save(Checkpoint(source=source, cursor="j2", pending=second))

        # A reader can inspect the saved wake while the poller still holds the lock.
        checkpoint = directory / "state.json"
        before = checkpoint.read_bytes()
        assert _call(capsys, "receipt", *state) == {
            "receipt": previous.model_dump(),
            "staged_id": second.id,
        }
        assert latest(directory) == previous
        assert checkpoint.read_bytes() == before

        inbox.begin("a" * 64)
        assert inbox.turn and inbox.turn.outcome == "unconfirmed"
        assert _call(capsys, "receipt", *state) == {"receipt": inbox.turn.model_dump()}


@pytest.mark.parametrize(
    "reply",
    [
        "print(json.dumps({'accepted': wake['id']}))",
        "print(json.dumps({'completed': 'wrong'}))",
        SUCCESS + "\nprint('{}')",
        SUCCESS + "\nsys.exit(1)",
        "print(json.dumps({'completed': wake['id'], 'detail': 'private'}))",
        "print('private' * 20000)",
        "import time\ntime.sleep(10)",
    ],
)
def test_unconfirmed_blocks_turn_queue_and_ack_until_local_resolution(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reply: str
) -> None:
    state, args, delivery = pending(tmp_path, capsys)
    command = ["run", *args, "--runner", *runner(tmp_path, reply), "--timeout", "2"]
    assert main(command) == 1
    result = capsys.readouterr()
    assert "agent receipt" in result.err and "private" not in result.err
    receipt = _call(capsys, "receipt", *state)["receipt"]
    assert receipt["id"] == delivery and receipt["outcome"] == "unconfirmed"
    assert receipt["finished_ms"] is None
    _rejected(capsys, "pending", *state)
    with locked(tmp_path / "inbox") as inbox:
        assert inbox.pending and inbox.pending.id == delivery
    _rejected(capsys, *command)
    _rejected(capsys, "wait", *args, "--receiver", *runner(tmp_path))
    _rejected(capsys, "ack", delivery, *state)
    _rejected(capsys, "resolve", "other", "abandoned", *state)
    assert _call(capsys, "receipt", *state)["receipt"] == receipt
    resolved = _call(capsys, "resolve", delivery, "abandoned", *state)["receipt"]
    assert resolved["outcome"] == "abandoned" and resolved["finished_ms"] is not None
    _rejected(capsys, "resolve", delivery, "owner_confirmed", *state)
    assert _call(capsys, "run", *args, "--runner", *runner(tmp_path))["receipt"] is None
    assert json.loads((tmp_path / "turns").read_text())["id"] == delivery


def test_exit_between_record_and_reply_never_restarts_a_turn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state, args, delivery = pending(tmp_path, capsys)
    command = ["run", *args, "--runner", *runner(tmp_path)]

    def interrupted(*args: Any, **kwargs: Any) -> None:
        # Another process can inspect this atomic snapshot during the active turn.
        turn = latest(tmp_path / "inbox")
        assert turn and turn.id == delivery and turn.outcome == "unconfirmed"
        with pytest.raises(ValueError, match="another process"), locked(tmp_path / "inbox"):
            pass
        raise KeyboardInterrupt

    with patch("neuromast.agent.turns.exchange", side_effect=interrupted):
        assert main(command) == 130
    _rejected(capsys, *command)
    assert not (tmp_path / "turns").exists()
    receipt = _call(capsys, "resolve", delivery, "owner_confirmed", *state)["receipt"]
    assert receipt["id"] == delivery and receipt["outcome"] == "owner_confirmed"


@pytest.mark.parametrize("fail_at", [1, 2])
def test_storage_failure_cannot_repeat_a_start_or_forget_an_uncertain_turn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fail_at: int
) -> None:
    state, args, delivery = pending(tmp_path, capsys)
    command = ["run", *args, "--runner", *runner(tmp_path)]
    replace = os.replace
    writes = 0

    def full(*args: Any, **kwargs: Any) -> None:
        nonlocal writes
        writes += 1
        if writes == fail_at:
            raise OSError("disk full")
        replace(*args, **kwargs)

    with patch.object(os, "replace", side_effect=full):
        _rejected(capsys, *command)
    _rejected(capsys, "pending", *state)
    with locked(tmp_path / "inbox") as inbox:
        assert inbox.pending and inbox.pending.id == delivery
    if fail_at == 1:
        assert not (tmp_path / "turns").exists()
        assert _call(capsys, *command)["receipt"]["outcome"] == "completed"
    else:
        _rejected(capsys, *command)
        assert _call(capsys, "receipt", *state)["receipt"]["outcome"] == "unconfirmed"
    assert json.loads((tmp_path / "turns").read_text())["id"] == delivery


def test_bounded_turns_obey_source_delay_and_print_each_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "inbox"
    with locked(directory) as inbox:
        count = 0

        def poll() -> dict[str, Any]:
            nonlocal count
            count += 1
            wake = NotesWake(id=str(count) * 32, kinds=["blind"], gap=False, more=False)
            inbox.save(Checkpoint(source=identity("sim"), cursor=f"j{count}", pending=wake))
            return {"next_poll_ms": count * 1000}

        with patch("neuromast.agent.turns.sleep") as sleep:
            result = serve(
                inbox, poll, runner(tmp_path), timeout=15, turns=3, cooldown=1, once=False
            )
        assert [call.args[0] for call in sleep.call_args_list] == [1, 2]
        emitted = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [r["receipt"]["id"] for r in [*emitted, result]] == [str(i) * 32 for i in (1, 2, 3)]
        assert count == 3 and inbox.pending is None


@pytest.mark.parametrize("option", ["--timeout", "--turns", "--cooldown"])
def test_invalid_budgets_never_start_a_runner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str
) -> None:
    state, args, _ = pending(tmp_path, capsys)
    command = ["run", *args, "--runner", *runner(tmp_path), option]
    for value in ("0", "9999"):
        _rejected(capsys, *command, value)
    if option == "--turns":
        _rejected(capsys, *command, "2")
    assert _call(capsys, "receipt", *state)["receipt"] is None
    assert not (tmp_path / "turns").exists()


def test_queue_pending_cannot_be_run_even_after_an_ambiguous_acceptance(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "fleet"
    plan = initialize_demo(home, run=False)
    state = ["--state", str(tmp_path / "inbox")]
    flags = [*state, "--home", str(home), "--once"]
    _call(capsys, "wait", *flags)
    with Fleet(home) as fleet:
        fleet.deploy(plan["revision"])
    _rejected(capsys, "wait", *flags, "--receiver", *runner(tmp_path, "sys.exit(1)"))
    wake = _call(capsys, "pending", *state)["pending"]
    assert _call(capsys, "receipt", *state) == {"receipt": None}
    assert json.loads((tmp_path / "turns").read_text()) == wake
    command = ["run", *flags, "--runner", *runner(tmp_path)]
    _rejected(capsys, *command)
    assert json.loads((tmp_path / "turns").read_text()) == wake
    _call(capsys, "ack", wake["id"], *state)
    assert _call(capsys, *command)["receipt"] is None
    assert _call(capsys, "receipt", *state) == {"receipt": None}
    _rejected(capsys, "wait", *flags)
    with Fleet(home) as fleet:
        fleet.stop()
    stopped = _call(capsys, *command)["receipt"]
    assert stopped["outcome"] == "completed" and stopped["id"] != wake["id"]
    assert len((tmp_path / "turns").read_text().splitlines()) == 2


def test_real_polls_run_in_order_and_require_the_same_site(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "fleet"
    plan = initialize_demo(home, run=False)
    state = ["--state", str(tmp_path / "inbox")]
    run = ["run", *state, "--runner", *runner(tmp_path), "--home"]
    assert _call(capsys, *run, str(home), "--once")["receipt"] is None
    other = tmp_path / "other"
    initialize_demo(other, run=False)
    _rejected(capsys, *run, str(other), "--once")
    with Fleet(home) as fleet:
        fleet.deploy(plan["revision"])

        def stop_after_first(delay: float) -> None:
            fleet.stop()

        with patch("neuromast.agent.turns.sleep", side_effect=stop_after_first) as pause:
            assert main([*run, str(home), "--turns", "2", "--cooldown", "9"]) == 0
            pause.assert_called_once_with(9)
    receipts = [json.loads(line)["receipt"] for line in capsys.readouterr().out.splitlines()]
    recorded = [json.loads(line) for line in (tmp_path / "turns").read_text().splitlines()]
    assert [wake["current"]["health"] for wake in recorded] == ["healthy", "stopped"]
    assert [w["id"] for w in recorded] == [r["id"] for r in receipts]
    assert _call(capsys, "receipt", *state)["receipt"] == receipts[-1]


@pytest.mark.parametrize(
    "damage",
    [
        {"version": 1},
        {"pending": None},
        {"turn": {"id": "0" * 32}},
        {"turn": {"finished_ms": 123}},
        {"turn": {"outcome": "completed", "finished_ms": 123}},
    ],
)
def test_inconsistent_turn_state_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], damage: dict[str, Any]
) -> None:
    state, args, _ = pending(tmp_path, capsys)
    _rejected(capsys, "run", *args, "--runner", *runner(tmp_path, "sys.exit(1)"))
    checkpoint = tmp_path / "inbox" / "state.json"
    value = json.loads(checkpoint.read_text())
    if "turn" in damage:
        value["turn"].update(damage["turn"])
    else:
        value.update(damage)
    checkpoint.write_text(json.dumps(value))
    _rejected(capsys, "receipt", *state)
    _rejected(capsys, "run", *args, "--runner", *runner(tmp_path))
    assert len((tmp_path / "turns").read_text().splitlines()) == 1


def test_interrupted_gateway_poll_preserves_checkpoint_and_retries_the_same_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / "inbox"
    command = [
        "run",
        "--sim-home",
        str(tmp_path / "sim"),
        "--state",
        str(state),
        "--once",
        "--runner",
        *runner(tmp_path),
    ]
    assert _call(capsys, *command)["receipt"] is None
    checkpoint = state / "state.json"
    saved = checkpoint.read_bytes()
    with patch.object(Client, "__aenter__", side_effect=OSError("private-notice")):
        assert main(command) == 1
    error = capsys.readouterr()
    assert not error.out
    assert json.loads(error.err) == {
        "error": "wake check interrupted, retry the same source and inbox"
    }
    assert checkpoint.read_bytes() == saved
    assert _call(capsys, *command)["receipt"] is None
    assert not (tmp_path / "turns").exists()
