"""Owner-scheduled status on simulated inputs. No effect, wake or host activity is implied."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors, record_digest
from neuromast.gateway.times import iso

from .rig import AGENT, BUTTON, READER, SOIL, Rig, record, regrant
from .test_attention import ROUTE


def schedule(rig: Rig, **changes: Any) -> dict[str, Any]:
    updated = regrant(record("grant.json"), **({"status_every_s": 2} | changes))
    rig.service.put_grant(updated)
    return updated


def route(rig: Rig, **changes: Any) -> None:
    rig.service.register_route(record("describe-routes.json")["routes"][0] | changes)


def restart(rig: Rig) -> None:
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)


def test_quiet_status_reports_only_input_health_and_consumes_no_budget(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    schedule(rig, wakes_per_hour=0, wakes_per_day=0, reserved_per_day=0)
    assert rig.gateway.tick() == []
    rig.advance(1999)
    assert rig.gateway.tick() == []
    rig.advance(1)
    (note,) = rig.gateway.tick()
    assert not errors(note, "note.schema.json")
    assert note["kind"] == "summary" and note["origin"] == "schedule"
    assert note["id"].startswith("occ:status-") and note["at"] == iso(rig.wall())
    assert set(note) == {"id", "kind", "origin", "at", "cursor", "journal_rev", "facts"}
    assert "facts" in note
    assert {f["fact"]: f["state"] for f in note["facts"]} == {
        "button": "fresh",
        "soil_raw": "fresh",
    }
    assert all(f["value"] is None and f["subject"] == "basil" for f in note["facts"])
    rig.port.plant.soil = None
    rig.advance(2000)
    (fault,) = rig.gateway.tick()
    assert "facts" in fault
    assert {f["fact"]: f["state"] for f in fault["facts"]} == {
        "button": "fresh",
        "soil_raw": "unknown",
    }
    assert fault["id"] != note["id"]
    assert rig.gateway.notes(AGENT, note["cursor"])["notes"] == [fault]
    assert rig.service.db.execute("SELECT principal FROM seen").fetchall() == []
    assert not rig.journal.entries(kinds=("wake", "reserve", "occurrence", "command", "run"))
    assert rig.cable.writes == 0


def test_status_clock_survives_restart_and_misses_do_not_burst(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    schedule(rig)
    assert not rig.gateway.tick()
    rig.advance(1900)
    restart(rig)
    rig.advance(100)
    (first,) = rig.gateway.tick()
    restart(rig)
    assert not rig.gateway.tick()
    rig.advance(101_000)
    (second,) = rig.gateway.tick()
    assert second["at"] == iso(rig.wall())
    assert rig.gateway.notes(AGENT, "j0")["notes"] == [first, second]
    rig.wall.ms -= 1000
    assert not rig.gateway.tick()
    rig.wall.ms += 1000
    rig.advance(1999)
    assert not rig.gateway.tick()
    rig.advance(1)
    assert len(rig.gateway.tick()) == 1


def test_owner_interval_change_restarts_the_clock_without_sending_early(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    schedule(rig)
    rig.gateway.tick()
    rig.advance(1900)
    schedule(rig, status_every_s=10)
    assert not rig.gateway.tick()
    rig.advance(9999)
    assert not rig.gateway.tick()
    rig.advance(1)
    (note,) = rig.gateway.tick()
    assert note["at"] == iso(rig.wall()) and rig.journal.count("note") == 1


def test_status_and_deadline_commit_together(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    schedule(rig)
    rig.gateway.tick()
    rig.advance(2000)
    with closing(sqlite3.connect(tmp_path / "journal.db", isolation_level=None)) as db:
        db.execute(
            "CREATE TRIGGER fail_note BEFORE INSERT ON journal WHEN NEW.kind='note' "
            "BEGIN SELECT RAISE(ABORT, 'simulated note failure'); END;"
        )
        with pytest.raises(sqlite3.IntegrityError, match="simulated note failure"):
            rig.gateway.tick()
        assert rig.journal.count("note") == 0
        db.execute("DROP TRIGGER fail_note")
    restart(rig)
    assert len(rig.gateway.tick()) == 1
    assert not rig.gateway.tick()
    assert rig.journal.count("note") == 1 and rig.journal.verify()


@pytest.mark.parametrize(
    "blocked",
    ["absent", "expired", "revoked", "observe_only", "watch_only", "not_allowed", "unregistered"],
)
def test_only_a_live_authorized_schedule_can_write_status(tmp_path: Path, blocked: str) -> None:
    rig = Rig(tmp_path)
    grant = schedule(rig)
    if blocked == "absent":
        del grant["attention"]["status_every_s"]
    elif blocked == "expired":
        grant["expires"] = iso(rig.wall() + 2000)
    elif blocked in ("observe_only", "watch_only"):
        grant["scopes"] = [blocked.split("_")[0]]
    elif blocked == "not_allowed":
        grant["attention"]["routes"] = []
    elif blocked == "unregistered":
        grant["route"] = "route:unregistered"
        grant["attention"]["routes"] = [grant["route"]]
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.gateway.tick()
    if blocked == "revoked":
        rig.service.revoke("grants", grant["id"])
    rig.advance(2000)
    assert not rig.gateway.tick()
    assert rig.journal.count("note") == 0


@pytest.mark.parametrize("change", ["read", "route", "principal", "revoke", "expire", "disable"])
def test_dispatch_rechecks_registration_grant_and_isolation(tmp_path: Path, change: str) -> None:
    rig = Rig(tmp_path)
    grant = schedule(rig)
    rig.gateway.tick()
    rig.advance(2000)
    (note,) = rig.gateway.tick()
    assert rig.gateway.deliverable(AGENT, note["id"])
    if change == "read":
        route(rig, delivery="read")
    elif change == "route":
        route(rig, purchase_isolated=False)
    elif change == "principal":
        rig.service.put_grant(regrant(grant | {"purchase_isolated": False}))
    elif change == "revoke":
        rig.service.revoke("grants", grant["id"])
    elif change == "expire":
        rig.service.put_grant(regrant(grant | {"expires": iso(rig.wall())}))
    else:
        del grant["attention"]["status_every_s"]
        rig.service.put_grant(regrant(grant))
    assert not rig.gateway.deliverable(AGENT, note["id"])
    if change in ("read", "route", "principal"):
        assert rig.gateway.notes(AGENT, "j0")["notes"] == [note]
        rig.advance(2000)
        (manual,) = rig.gateway.tick()
        assert not rig.gateway.deliverable(AGENT, manual["id"])
        assert rig.gateway.notes(AGENT, note["cursor"])["notes"] == [manual]


def test_grants_sharing_a_route_only_see_their_own_scheduled_health(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    schedule(rig, inputs=[BUTTON])
    reader = record("grant-reader.json") | {"scopes": ["observe", "watch"], "route": ROUTE}
    rig.service.put_grant(
        regrant(
            reader, status_every_s=2, routes=[ROUTE], inputs=[SOIL], evidence_policy_max="summary"
        )
    )
    rig.gateway.tick()
    rig.advance(2000)
    assert len(rig.gateway.tick()) == 2
    for principal, expected in ((AGENT, "button"), (READER, "soil_raw")):
        notes: Any = rig.gateway.notes(principal, "j0")["notes"]
        assert len(notes) == 1 and [f["fact"] for f in notes[0]["facts"]] == [expected]
        changes = rig.gateway.observe(principal, {"mode": "changes", "cursor": "j0"})
        assert changes["notes"] == notes
    schedule(rig, inputs=[SOIL])
    assert rig.gateway.notes(AGENT, "j0")["notes"] == []


@pytest.mark.parametrize("limited", ["no_evidence", "no_bytes", "no_subject"])
def test_status_without_visible_evidence_is_a_timestamp_only(tmp_path: Path, limited: str) -> None:
    rig = Rig(tmp_path)
    grant = schedule(rig)
    if limited == "no_evidence":
        grant["attention"]["evidence_policy_max"] = "none"
    elif limited == "no_bytes":
        grant["attention"]["evidence_max_bytes"] = 1
    else:
        grant["subjects"] = ["another-room"]
    rig.service.put_grant(regrant(grant))
    rig.gateway.tick()
    rig.advance(2000)
    (status,) = rig.gateway.tick()
    assert set(status) == {"id", "kind", "origin", "at", "cursor", "journal_rev"}
    assert not errors(status, "note.schema.json")


def test_retaining_observations_can_drop_the_first_status_clock_safely(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    # Keep the fixture grant's daily interval and the approval bound to that exact grant.
    rig.gateway.tick()
    rig.advance(1000)
    rig.gateway.tick()
    rig.journal.prune(rig.journal.head())
    restart(rig)
    assert rig.journal.verify() and not rig.journal.retained_only
    assert not rig.gateway.tick()
    assert rig.pulse("after-observation-prune")["state"] == "running"
    rig.advance(86_400_000)
    assert len(rig.gateway.tick()) == 1
