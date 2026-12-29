"""Startup verification, retention and device-first stops against a simulated plant."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import errors
from neuromast.mcp.results import explain
from neuromast.mcp.tools import Tools
from neuromast.wiring import Local, Opened, token_digest

from .rig import AGENT, LAMP, READER, THING, Rig
from .test_routines import Offline, approve, routine_rig

KEY = b"test journal key"
STOP = {"action": "stop", "scope": LAMP, "cmd": "stop"}


def reopen(rig: Rig, folder: Path, key: bytes = KEY) -> Gateway:
    rig.journal.close()
    rig.journal = Journal(folder / "journal.db", key, rig.wall)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    return rig.gateway


def change(folder: Path, statements: str) -> None:
    with closing(sqlite3.connect(folder / "journal.db")) as db:
        db.executescript(statements)


def verify_refusal(answer: dict[str, Any], field: str = "journal_integrity") -> None:
    assert not errors(answer, "tools/nm_request.result.json")
    assert answer["receipt"] == "rcpt:none" and answer["journal_rev"] == 0
    refusal = answer["refused"]
    assert (refusal["reason"], refusal["retry"], refusal["field"]) == (
        "fault",
        "after_owner",
        field,
    )
    assert "authorized stop" in explain(refusal)


@pytest.mark.parametrize(
    "defect,statement",
    [
        ("key", ""),
        ("body", "DROP TRIGGER journal_no_update; UPDATE journal SET body = '{}' WHERE rev = 1"),
        ("json", "DROP TRIGGER journal_no_update; UPDATE journal SET body = '{' WHERE rev = 1"),
        ("shape", "DROP TRIGGER journal_no_update; UPDATE journal SET body = 'null' WHERE rev = 1"),
        ("sig", "DROP TRIGGER journal_no_update; UPDATE journal SET sig = 'bad' WHERE rev = 1"),
        ("gap", "DROP TRIGGER journal_no_delete; DELETE FROM journal WHERE rev = 2"),
        ("high", "UPDATE meta SET value = '999' WHERE name = 'floor'"),
        ("empty", "UPDATE meta SET value = '999' WHERE name = 'floor'; DELETE FROM journal"),
        ("negative", "UPDATE meta SET value = '-2' WHERE name = 'floor'"),
        ("malformed", "UPDATE meta SET value = 'not a number' WHERE name = 'floor'"),
        ("missing", "DELETE FROM meta WHERE name = 'floor_prev'"),
        ("anchor", "UPDATE meta SET value = 'bad' WHERE name = 'floor_prev'"),
        (
            "hidden",
            "UPDATE meta SET value = '2' WHERE name = 'floor'; "
            "UPDATE meta SET value = (SELECT prev FROM journal WHERE rev = 2) "
            "WHERE name = 'floor_prev'",
        ),
    ],
)
def test_verification_precedes_projection_and_recovery(
    tmp_path: Path, defect: str, statement: str
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    assert rig.pulse("started")["state"] == "running"
    assert rig.port.plant.outputs["lamp"] is not None
    before = rig.session.ids
    change(tmp_path, statement)
    gateway = reopen(rig, tmp_path, b"different" if defect == "key" else KEY)
    assert rig.journal.quarantined and not rig.journal.verify()
    assert not gateway.state.snapshot()
    assert gateway.executor.command("started") is None
    assert gateway.tick() == []
    assert not gateway.deliverable(AGENT, "unverified")
    card = gateway.describe(AGENT, {})
    assert not errors(card, "tools/nm_describe.result.json")
    assert "Journal verification failed" in str(card["next"])
    assert not ({"subjects", "left", "objectives"} & card.keys())
    with pytest.raises(OSError, match="Journal verification"):
        gateway.observe(AGENT, {"mode": "command", "cmd": "started"})
    with pytest.raises(sqlite3.IntegrityError, match="Journal verification"):
        rig.journal.append("fact", {"value": 1})
    verify_refusal(rig.pulse("blocked"))
    verify_refusal(dict(gateway.request(AGENT, {"action": "renew", "cmd": "started"})))
    assert rig.session.ids == before  # no startup readback, challenge or write on untrusted data
    assert rig.cable.writes == 1

    denied: dict[str, Any] = dict(gateway.request(READER, STOP))
    assert denied["refused"]["field"] == "scope" and rig.port.plant.outputs["lamp"] is not None
    stopped = gateway.request(AGENT, STOP)
    assert not errors(stopped, "tools/nm_request.result.json")
    assert (stopped["state"], stopped["receipt"]) == ("safe", "rcpt:none")
    assert rig.port.plant.outputs["lamp"] is None and "lamp" in rig.link.latched


def test_a_broken_database_still_allows_a_scoped_stop(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert rig.pulse("started")["state"] == "running"
    rig.journal.close()
    (tmp_path / "journal.db").write_bytes(b"unreadable simulator fixture")
    gateway = reopen(rig, tmp_path)
    assert gateway.tick() == []
    verify_refusal(rig.pulse("blocked"))
    assert gateway.request(AGENT, STOP)["state"] == "safe"
    assert rig.port.plant.outputs["lamp"] is None


def test_a_failed_check_is_latched_until_reopen_with_the_right_key(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    initial = rig.journal.head()
    gateway = reopen(rig, tmp_path, b"different")
    assert gateway.tick() == []
    verify_refusal(rig.pulse("blocked"))
    assert rig.journal.head() == initial
    reopened = reopen(rig, tmp_path)
    assert not reopened.journal.quarantined
    assert rig.pulse("permitted")["state"] == "running"


def test_external_change_before_an_effect_is_rechecked(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    before = rig.session.ids
    change(tmp_path, "DROP TRIGGER journal_no_update; UPDATE journal SET sig='bad' WHERE rev=1")
    verify_refusal(rig.pulse("blocked"))
    assert not rig.cable.writes and rig.session.ids == before
    assert rig.gateway.request(AGENT, STOP)["state"] == "safe"


def test_corrupt_history_cannot_be_removed_by_retention(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    before = rig.journal.head()
    change(tmp_path, "DROP TRIGGER journal_no_update; UPDATE journal SET sig='bad' WHERE rev=1")
    with pytest.raises(sqlite3.IntegrityError, match="verification"):
        rig.journal.prune(before)
    assert rig.journal.floor() == 1 and rig.journal.head() == before
    assert not rig.journal.verify()


@pytest.mark.parametrize("kind", ["command", "renewal", "routine_run", "outcome", "receipt"])
def test_retention_never_removes_effect_evidence(tmp_path: Path, kind: str) -> None:
    rig = Rig(tmp_path)
    items = rig.journal.append_many([(kind, "evidence", {}), ("gap", None, {})])
    with pytest.raises(ValueError, match="evidence"):
        rig.journal.prune(items[-1].rev)
    assert rig.journal.entries() == items
    assert rig.journal.floor() == 1 and rig.journal.verify()


def pruned(tmp_path: Path) -> Rig:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    rig.advance(1000)
    rig.gateway.tick()
    assert rig.journal.head() >= 4
    rig.journal.prune(2)
    rig.journal.prune(3)
    return rig


def test_verified_observation_retention_preserves_future_actions(tmp_path: Path) -> None:
    rig = pruned(tmp_path)
    gateway = reopen(rig, tmp_path)
    assert rig.journal.verify() and rig.journal.floor() == 3
    assert not rig.journal.retained_only
    changes = gateway.observe(READER, {"mode": "changes", "cursor": "j0"})
    assert changes["gap"] and changes["facts"]
    assert rig.pulse("after-prune")["state"] == "running"
    assert rig.journal.verify()


def test_a_legacy_suffix_is_readable_but_pruning_again_cannot_certify_it(tmp_path: Path) -> None:
    rig = pruned(tmp_path)
    change(tmp_path, "DELETE FROM meta WHERE name='observations_pruned'")
    gateway = reopen(rig, tmp_path)
    assert rig.journal.verify() and rig.journal.retained_only
    assert gateway.observe(READER, {"mode": "snapshot"})["facts"]
    missing: Any = gateway.observe(AGENT, {"mode": "command", "cmd": "possibly-old"})
    assert not errors(missing, "tools/nm_observe.result.json")
    assert missing["gap"] and missing["command"]["state"] == "unknown"
    assert "Earlier commands" in str(gateway.describe(AGENT, {})["next"])
    hint = str(gateway.describe(READER, {})["next"])
    assert "nm_observe in snapshot mode" in hint and "gap unknown" in hint
    assert "owner" in hint and "stops remain available" in hint
    verify_refusal(rig.pulse("no-prefix"), "journal_retention")
    rig.journal.prune(4)
    assert rig.journal.verify() and rig.journal.retained_only
    gateway = reopen(rig, tmp_path)
    verify_refusal(rig.pulse("blocked-again"), "journal_retention")
    assert not rig.cable.writes and gateway.request(AGENT, STOP)["state"] == "safe"


def test_a_changed_observation_checkpoint_fails_closed(tmp_path: Path) -> None:
    rig = pruned(tmp_path)
    change(tmp_path, "UPDATE meta SET value='damaged' WHERE name='observations_pruned'")
    reopen(rig, tmp_path)
    verify_refusal(rig.pulse("bad-checkpoint"))
    assert not rig.cable.writes


def test_a_cut_containing_non_observation_records_does_not_get_a_checkpoint(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.journal.append("calibration_point", {"scripted": True})
    rig.gateway.tick()
    rig.journal.prune(2)
    assert rig.journal.verify() and rig.journal.retained_only
    verify_refusal(rig.pulse("blocked"), "journal_retention")


def test_approved_routines_stay_blocked_on_restart(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, on_loss="stop")
    change(tmp_path, "DROP TRIGGER journal_no_update; UPDATE journal SET sig='bad' WHERE rev=1")
    gateway = reopen(rig, tmp_path)
    verify_refusal(dict(gateway.request(AGENT, run)))
    assert not rig.cable.writes and gateway.tick() == []


def test_corruption_during_an_active_routine_applies_its_loss_policy(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, on_loss="stop")
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    assert rig.port.plant.outputs["lamp"] is not None
    change(tmp_path, "DROP TRIGGER journal_no_update; UPDATE journal SET sig='bad' WHERE rev=1")
    assert rig.gateway.tick() == []
    assert rig.port.plant.outputs["lamp"] is None
    rig.advance(1000)
    assert rig.gateway.tick() == []
    assert rig.cable.writes == 1


def test_checkpoint_for_an_earlier_cut_cannot_validate_a_later_cut(tmp_path: Path) -> None:
    rig = pruned(tmp_path)
    path = tmp_path / "journal.db"
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        old = db.execute("SELECT value FROM meta WHERE name = 'observations_pruned'").fetchone()
        assert old is not None
        rig.journal.prune(4)
        assert rig.journal.verify()
        db.execute("UPDATE meta SET value = ? WHERE name = 'observations_pruned'", old)
    reopen(rig, tmp_path)
    verify_refusal(rig.pulse("old-checkpoint"))
    assert not rig.cable.writes


def test_retention_failure_rolls_back_both_checkpoint_and_floor(tmp_path: Path) -> None:
    rig = pruned(tmp_path)
    before = rig.journal.entries()
    change(
        tmp_path,
        "CREATE TRIGGER fail_cut BEFORE DELETE ON journal "
        "BEGIN SELECT RAISE(ABORT, 'simulated storage failure'); END;",
    )
    with pytest.raises(sqlite3.IntegrityError, match="simulated storage failure"):
        rig.journal.prune(4)
    assert rig.journal.entries() == before and rig.journal.floor() == 3
    assert rig.journal.verify() and not rig.journal.retained_only
    assert rig.pulse("retention-rolled-back")["state"] == "running"


def test_quarantine_stop_uses_the_confirmed_scope_during_authority_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    assert rig.pulse("started")["state"] == "running"
    gateway = reopen(rig, tmp_path, b"different")
    offline = Offline()
    monkeypatch.setattr(rig.authority, "transport", offline)
    assert gateway.request(AGENT, STOP)["state"] == "safe"
    assert not offline.calls and rig.port.plant.outputs["lamp"] is None


def test_a_verified_cut_preserves_the_first_open_command_and_fence(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    assert rig.pulse("original")["state"] == "running"
    original = rig.journal.last("command", "original")
    assert original is not None and original.rev > 1
    rig.journal.prune(original.rev)
    rig.port.reboot()
    rig.session.reconnect()
    rig.drivers.health(THING)
    gateway = reopen(rig, tmp_path)
    gateway.tick()
    assert rig.journal.verify() and not rig.journal.retained_only
    previous: Any = gateway.observe(AGENT, {"mode": "command", "cmd": "original"})
    assert previous["command"]["state"] == "unknown"
    assert rig.pulse("different")["refused"]["reason"] == "fenced"
    assert rig.cable.writes == 1


@pytest.mark.anyio
async def test_mcp_reports_the_failure_and_still_delivers_a_stop(tmp_path: Path) -> None:
    def open_rig() -> Opened:
        nonlocal rig
        rig = Rig(tmp_path)
        Rig.open.remove(rig)
        assert rig.pulse("active")["state"] == "running"
        return reopen(rig, tmp_path, b"incorrect"), rig.close

    rig: Rig
    local = Local(open_rig, {token_digest("owner-issued-test-token"): AGENT})
    try:
        tools = Tools(local, AGENT)
        card = await tools.call("nm_describe", {})
        assert not card.is_error and card.structured_content
        assert "Journal verification" in card.structured_content["next"]
        params = await local.call(lambda _: rig.ask("blocked", 100))
        blocked = await tools.call("nm_request", params)
        assert blocked.is_error and blocked.structured_content
        verify_refusal(dict(blocked.structured_content))
        stopped = await tools.call("nm_request", STOP)
        assert not stopped.is_error and stopped.structured_content
        assert stopped.structured_content["state"] == "safe"
        assert stopped.structured_content["receipt"] == "rcpt:none"
        assert await local.call(lambda _: rig.port.plant.outputs["lamp"]) is None
        assert await local.call(lambda _: rig.cable.writes) == 1
    finally:
        local.close()
