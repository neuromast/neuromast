"""Durable state across agents, late replies, abrupt exit, restarts and offline intervals."""

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Program, cycle, freshness, runtime
from neuromast.fleet.ledger import Conflict
from neuromast.fleet.schema import Obj
from neuromast.gateway.times import system_clock

from .test_runtime import candidate, demo, setup


def test_two_agents_and_a_lost_deploy_reply(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as first, Fleet(tmp_path) as second:
        one = first.plan(candidate("first"))
        two = second.plan(candidate("second"))
        assert one["state_id"] == two["state_id"]
        with patch.object(cycle, "classify", wraps=cycle.classify) as classifier:
            result = first.deploy(one["revision"], if_state=one["state_id"], agent=True)
            assert result["operation"] == one["state_id"]
            with pytest.raises(Conflict):
                second.deploy(two["revision"], if_state=two["state_id"], agent=True)
            with pytest.raises(Conflict):
                second.deploy(two["revision"], agent=True)
            again = first.deploy(one["revision"], if_state=one["state_id"], agent=True)
            assert again["outcome"] == "recorded" and "facts" not in again
            assert again["receipt"]["completed"] == result["seq"]
            classifier.assert_called_once()
        diff = second.review(two["revision"])
        assert diff["changes"]["base"] == one["revision"]
        assert diff["changes"]["settings"] == ["name"]
        assert not diff["changes"]["bindings_changed"]
        assert second.status()["active"] == one["revision"]
        new = second.deploy(two["revision"], if_state=diff["state_id"], agent=True)
        assert new["outcome"] == "ok"
        # Returning to an identical program does not restore the first state ID.
        with pytest.raises(Conflict):
            first.rollback(one["revision"], if_state=diff["state_id"], agent=True)
        restored = second.rollback(one["revision"], if_state=new["state_id"], agent=True)
        assert restored["revision"] == one["revision"]
        assert restored["state_id"] != one["state_id"]
        assert first.receipt(new["operation"])["outcome"] == "ok"
        assert first.status()["active"] == one["revision"]


def test_stop_blocks_old_review_and_repeated_run_never_resumes(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        started = fleet.deploy(rev, agent=True)
        token = started["state_id"]
        event = fleet.run(rev, if_state=token)
        assert fleet.run(rev, if_state=token)["outcome"] == "recorded"
        fleet.stop()
    with Fleet(tmp_path) as fleet:
        again = fleet.run(rev, if_state=token)
        assert again["receipt"]["completed"] == event["seq"]
        assert fleet.history(1)[0]["action"] == "stop"
        assert all(f["value"] is None for f in fleet.status()["last"]["facts"].values())
        with pytest.raises(Conflict):
            fleet.deploy(rev, if_state=event["state_id"], agent=True)
        with pytest.raises(Conflict):
            fleet.deploy(rev, agent=True)
        assert not fleet.status()["running"]
        assert fleet.deploy(rev, if_state=fleet.status()["state_id"], agent=True)["outcome"] == "ok"


def test_started_without_commit_is_never_reexecuted(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        plan = fleet.plan(candidate())
        with (
            patch.object(cycle, "classify", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            fleet.deploy(plan["revision"], if_state=plan["state_id"])
    with Fleet(tmp_path) as other, patch.object(cycle, "classify") as no_device:
        assert other.status()["unconfirmed"]["outcome"] == "unknown"
        result = other.deploy(plan["revision"], if_state=plan["state_id"])
        assert result["outcome"] == "unknown" and result["receipt"]["completed"] is None
        no_device.assert_not_called()
        assert not other.status()["running"]


def test_clock_expiry_invalidates_conditional_reads_and_remembers_age(tmp_path: Path) -> None:
    setup(tmp_path)
    now = system_clock()
    with (
        Fleet(tmp_path) as fleet,
        patch.object(freshness, "elapsed_ms", return_value=0),
        patch.object(cycle, "system_clock", return_value=now),
        patch.object(runtime, "system_clock", return_value=now) as clock,
    ):
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        current = fleet.status()
        clock.return_value += 1000
        assert fleet.status(current["view"])["unchanged"]
        clock.return_value = now + 60_000
        expired = fleet.status(current["view"])
        assert expired["health"] == "degraded"
        assert expired["cursor"] == current["cursor"]
        raw = expired["last"]["facts"]["raw"]
        assert raw["value"] is None
        assert raw["last_valid"]["age_ms"] == 60_000
        assert raw["last_valid"]["value"] == 27800
        assert raw["last_valid"]["simulated"]
        clock.return_value = now - 1
        lost_time = fleet.status(expired["view"])
        assert not lost_time["clock_ready"]
        assert lost_time["last"]["facts"]["raw"]["last_valid"]["age_ms"] is None


def test_last_known_is_per_step_and_never_drives_a_dependent(tmp_path: Path) -> None:
    setup(tmp_path)
    program: Obj = demo("program")
    program["steps"]["memory"] = {"op": "read", "device": "edge", "channel": "memory_available_mib"}
    program["steps"]["flag"] = {
        "op": "threshold",
        "source": "memory",
        "test": "above",
        "value": 100,
    }
    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", return_value=144) as read:
        rev = fleet.plan(Program.model_validate(program))["revision"]
        fleet.authorize(rev, approve=True)
        fleet.deploy(rev)
        fleet.db.execute("UPDATE slot SET last_io=0")
        fleet.db.commit()
        read.side_effect = OSError("counter missing")
        assert fleet.run(rev)["outcome"] == "degraded"
    with Fleet(tmp_path) as fleet:
        facts = fleet.status()["last"]["facts"]
        assert facts["memory"]["last_valid"]["value"] == 144
        assert facts["memory"]["value"] is None and facts["flag"]["value"] is None
        assert facts["advice"]["value"] == "inspect_pot"
        assert "last_valid" not in facts["advice"]


def test_resume_pages_stay_on_the_right_site_and_detect_gaps(tmp_path: Path) -> None:
    setup(tmp_path / "east")
    setup(tmp_path / "west")
    with Fleet(tmp_path / "east") as east, Fleet(tmp_path / "west") as west:
        initial = east.status()["cursor"]
        assert not east.changes(initial)["events"]
        rev = east.plan(candidate())["revision"]
        result = east.deploy(rev)
        page = east.changes(initial, 2)
        assert [e["action"] for e in page["events"]] == ["plan", "started"]
        assert page["more"]
        end = east.changes(page["cursor"], 2)
        assert end["events"][0]["action"] == "deploy"
        assert not end["more"] and east.status()["cursor"] == end["cursor"]
        assert west.changes(initial)["gap"]
        with pytest.raises(ValueError, match="cursor"):
            east.changes("invalid")
        with pytest.raises(ValueError):
            east.changes(initial, 100)
        for _ in range(130):
            east.run(rev)
        assert east.changes(initial)["gap"]
        assert east.receipt(result["operation"])["outcome"] == "unknown"
        with pytest.raises(Conflict):
            east.deploy(rev, if_state=result["operation"])
        assert east.db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 0


def test_existing_database_upgrades_without_discarding_approval(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as first:
        rev = first.plan(candidate())["revision"]
        first.authorize(rev, approve=True)
        first.deploy(rev)
    with sqlite3.connect(tmp_path / "fleet.sqlite") as db:
        db.executescript("DROP TABLE receipts; DROP TABLE control;")
    db.close()
    with Fleet(tmp_path) as current:
        assert current.status()["active"] == rev
        assert current.review(rev)["approved"]
        other = current.plan(candidate("next"))["revision"]
        with pytest.raises(Conflict):
            current.deploy(other, agent=True)
        assert current.deploy(other, if_state=current.status()["state_id"])["outcome"] == "ok"


def test_orphaned_switch_pauses_automatic_work_until_checked_even_after_history_rotation(
    tmp_path: Path,
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        old = fleet.plan(candidate("first"))["revision"]
        fleet.deploy(old)
        change = fleet.plan(candidate("second"))
        with (
            patch.object(cycle, "classify", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            fleet.deploy(change["revision"], if_state=change["state_id"])
    with Fleet(tmp_path) as fleet, fleet.supervisor():
        status = fleet.status()
        assert status["health"] == "unconfirmed"
        assert status["next_sample_at"] is None
        assert status["last"]["facts"]["raw"]["value"] is None
        assert status["unconfirmed"]["operation"] == change["state_id"]
        with pytest.raises(PermissionError, match="owner inspection"):
            fleet.run(old)
        # No legitimate resume by rotating the journal or issuing a fresh review.
        for _ in range(257):
            fleet.stop()
        still = fleet.status()
        assert fleet.changes(status["cursor"])["gap"]
        assert still["unconfirmed"]["operation"] == change["state_id"]
        with pytest.raises(PermissionError, match="owner inspection"):
            fleet.deploy(old, if_state=still["state_id"])
        with pytest.raises(ValueError, match="operation ID"):
            fleet.acknowledge(still["state_id"])
        event = fleet.acknowledge(change["state_id"])
        assert not event["confirmed"]
        assert fleet.status()["health"] == "stopped"
        assert not fleet.status()["running"]
        receipt = fleet.receipt(change["state_id"])
        assert receipt["outcome"] == "unknown" and receipt["acknowledged"] == event["seq"]
        assert receipt["completed"] is None
        with pytest.raises(Conflict):
            fleet.deploy(old, if_state=still["state_id"])
        assert fleet.deploy(old, if_state=fleet.status()["state_id"])["outcome"] == "ok"
        assert fleet.status()["health"] == "healthy"
