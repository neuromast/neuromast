"""Upgrade a pre-ledger fixture site without guessing whether interrupted I/O finished."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Site, cycle, runtime
from neuromast.fleet.overview import render
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Classify, Obj
from neuromast.fleet.server import Surface
from neuromast.gateway.times import iso, system_clock

from .test_runtime import candidate, demo, setup

Event = tuple[str, str, Obj]


def legacy(home: Path, events: list[Event]) -> dict[str, str]:
    """Make the old tables directly, including a committed activation and two staged plans."""
    setup(home)
    site = Site.model_validate(demo("site"))
    plans = {name: Plan.build(site, candidate(name)) for name in ("current", "other")}
    at = iso(system_clock())
    sample = {"outcome": "ok", "facts": cycle.Cycle(plans["current"], lambda: True).run()}
    history: list[Event] = [
        ("started", "current", {"operation": "deploy"}),
        ("deploy", "current", sample),
        *events,
    ]
    with closing(sqlite3.connect(home / "fleet.sqlite")) as db, db:
        db.executescript(runtime.SETUP)
        for plan in plans.values():
            db.execute(
                "INSERT INTO plans(revision,program,approved) VALUES(?,?,1)",
                (plan.revision, plan.program.model_dump_json()),
            )
        db.execute(
            "UPDATE slot SET active=?, previous=?, running=1, epoch=2, last_at=?, last_result=?",
            (plans["current"].revision, plans["other"].revision, at, json.dumps(sample)),
        )
        for action, name, event in history:
            db.execute(
                "INSERT INTO events(at,action,revision,result) VALUES (?,?,?,?)",
                (at, action, plans[name].revision, json.dumps(event)),
            )
    return {name: plan.revision for name, plan in plans.items()}


@pytest.mark.parametrize("action", ["deploy", "rollback", "run"])
def test_upgrade_pauses_a_watcher_until_the_owner_checks_the_interruption(
    tmp_path: Path, action: str
) -> None:
    target = "current" if action == "run" else "other"
    revisions = legacy(
        tmp_path, [("started", target, {"operation": action}), ("plan", "other", {"name": "other"})]
    )
    with Fleet(tmp_path) as site, site.supervisor(), patch.object(cycle.Cycle, "run") as sample:
        status = site.status()
        assert status["health"] == "unconfirmed" and status["next_sample_at"] is None
        assert status["active"] == revisions["current"]
        review = site.review(revisions["current"])
        assert review["approved"] and review["next"] == status["next"]
        assert site.preflight(revisions["current"])["next"] == "inspect_unconfirmed_operation"
        assert site.report(revisions[target])["unconfirmed"]
        pending = status["unconfirmed"]
        assert pending["action"] == action and pending["revision"] == revisions[target]
        assert pending["started"] == 3 and pending["at"] == site.history()[1]["at"]
        assert pending["outcome"] == "unknown" and pending["completed"] is None
        assert [e["action"] for e in site.history()] == ["plan", "started", "deploy", "started"]
        with pytest.raises(PermissionError, match="inspection"):
            site.scheduled(status["active"], status["last_at"])
        call = Surface(tmp_path, "operate").call(
            "nm_fleet_run", {"revision": status["active"], "if_state": status["state_id"]}
        )
        assert call.is_error and call.structured_content
        assert call.structured_content["error"] == "owner_inspection_required"
        sample.assert_not_called()
    with Fleet(tmp_path) as site:
        assert site.status()["unconfirmed"] == pending
        site.acknowledge(pending["operation"])
    with Fleet(tmp_path) as site:
        assert site.status()["health"] == "stopped"
        receipt = site.receipt(pending["operation"])
        assert receipt["outcome"] == "unknown" and receipt["acknowledged"]
        assert site.deploy(status["active"], if_state=site.status()["state_id"])["outcome"] == "ok"


@pytest.mark.parametrize("outcome", ["ok", "failed", "degraded", "cancelled"])
def test_upgrade_leaves_committed_cycles_and_interleaved_events_alone(
    tmp_path: Path, outcome: str
) -> None:
    legacy(
        tmp_path,
        [
            ("started", "current", {"operation": "run"}),
            ("approve", "other", {"approved": True}),
            ("run", "current", {"outcome": outcome}),
        ],
    )
    with Fleet(tmp_path) as site, site.supervisor():
        status = site.status()
        assert "unconfirmed" not in status and status["next_sample_at"]
        assert site.history(1)[0]["result"] == {"outcome": outcome}
        assert site.db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 0


@pytest.mark.parametrize(("action", "target"), [("run", "other"), ("deploy", "current")])
def test_an_unrelated_completion_cannot_confirm_a_start(
    tmp_path: Path, action: str, target: str
) -> None:
    revisions = legacy(
        tmp_path,
        [("started", "current", {"operation": "run"}), (action, target, {"outcome": "ok"})],
    )
    with Fleet(tmp_path) as site:
        pending = site.status()["unconfirmed"]
        assert pending["action"] == "run" and pending["revision"] == revisions["current"]


def test_concurrent_migration_preserves_each_orphan_once(tmp_path: Path) -> None:
    revisions = legacy(
        tmp_path,
        [
            ("started", "current", {"operation": "run"}),
            ("started", "current", {"operation": "run"}),
            ("run", "current", {"outcome": "ok"}),
            ("started", "other", {"operation": "deploy"}),
            ("stop", "current", {"running": False}),
        ],
    )

    def status(_: int) -> Obj:
        with Fleet(tmp_path) as site:
            return site.status()["unconfirmed"]

    with ThreadPoolExecutor(max_workers=4) as clients:
        pending = list(clients.map(status, range(8)))
    assert all(item == pending[0] for item in pending)
    assert pending[0]["started"] == 6
    with Fleet(tmp_path) as site:
        assert site.report(revisions["current"])["unconfirmed"]
        assert site.report(revisions["other"])["unconfirmed"]
        assert site.acknowledge(pending[0]["operation"])["next"] == "inspect_unconfirmed_operation"
    with Fleet(tmp_path) as site:
        earlier = site.status()["unconfirmed"]
        assert earlier["started"] == 3 and earlier["action"] == "run"
        assert not site.report(revisions["other"])["unconfirmed"]
        assert site.report(revisions["current"])["unconfirmed"]
        assert site.acknowledge(earlier["operation"])["next"] == "review_before_restart"
    with Fleet(tmp_path) as site:
        assert "unconfirmed" not in site.status()
        assert site.db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 2


def test_a_live_cycle_should_be_allowed_to_finish_without_inspection(tmp_path: Path) -> None:
    revisions = legacy(tmp_path, [])
    active = revisions["current"]
    with Fleet(tmp_path) as site, Fleet(tmp_path) as reader:
        classify = cycle.classify

        def check_during_sample(step: Classify, inputs: list[float]) -> str:
            assert reader.status()["next"] == "wait_for_cycle"
            assert reader.review(active)["next"] == "wait_for_cycle"
            assert reader.preflight(active)["next"] == "wait_for_cycle"
            assert not reader.report(active)["unconfirmed"]
            return classify(step, inputs)

        with patch.object(cycle, "classify", side_effect=check_during_sample) as sampled:
            assert site.run(active)["outcome"] == "ok"
            sampled.assert_called_once()
        assert site.review(active)["next"] == "deploy"


def test_an_invalid_legacy_start_cannot_commit_a_partial_migration(tmp_path: Path) -> None:
    legacy(
        tmp_path,
        [
            ("started", "current", {}),
            ("started", "other", {"operation": "deploy"}),
        ],
    )
    with pytest.raises(sqlite3.DatabaseError, match="legacy"), Fleet(tmp_path):
        pytest.fail("an unidentifiable operation must not permit sampling")
    with closing(sqlite3.connect(tmp_path / "fleet.sqlite")) as db, db:
        assert db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM control").fetchone()[0] == 0
        db.execute("UPDATE events SET result=? WHERE seq=3", (json.dumps({"operation": "run"}),))
    with Fleet(tmp_path) as site:
        assert site.status()["unconfirmed"]["started"] == 4
        assert site.db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 2


def test_upgraded_active_site_directs_operator_to_sample_without_redeployment(
    tmp_path: Path,
) -> None:
    revisions = legacy(tmp_path, [])
    rev = revisions["current"]
    with Fleet(tmp_path) as site:
        history = site.history()
        with patch.object(cycle.Cycle, "run", side_effect=AssertionError):
            review = site.review(rev)
            status = site.status()
            assert review["approved"] and status["running"] and status["health"] == "degraded"
            assert review["next"] == status["next"] == "run_once_or_start_watcher"
            assert site.preflight(rev)["next"] == status["next"]
            assert "fleet --home SITE run REVISION" in render(status)
            assert site.review(revisions["other"])["next"] == "deploy"
            same = site.deploy(rev, if_state=review["state_id"], agent=True)
            assert same["outcome"] == "already_active" and same["next"] == "read_status"
            assert site.history() == history
            assert site.receipt(review["state_id"])["reason"] == "no_receipt"
        event = site.run(rev, if_state=review["state_id"])
        assert event["outcome"] == "ok" and site.status()["health"] == "healthy"
