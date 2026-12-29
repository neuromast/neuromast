"""A restored grant never inherits its previous owner's approval or supervision gestures."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.authority import Service
from neuromast.gateway.console import Refused
from neuromast.gateway.records import record_digest

from .rig import AGENT, LAMP, READER, Rig, record, rehearse
from .test_artifacts import approve, evaluated, grant_build, install, owner_console
from .test_authority import acting, challenge, rule_begin
from .test_holds import configure_hold, hold

GRANT = record("grant.json")["id"]


def current(rig: Rig) -> dict[str, Any]:
    grant = rig.service.console_grant(GRANT)
    assert grant is not None
    return grant


def restore(rig: Rig) -> None:
    grant = current(rig)
    assert rig.service.revoke("grants", GRANT) == "complete"
    rig.service.set_console_grant(grant | {"revision": grant["revision"] + 1})


def test_restoration_needs_fresh_approval_even_for_the_same_rule_digest(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    rule = acting(rig)
    assert "challenge" in rule_begin(rig, rule)
    old = rehearse(rig, rule)
    credential = owner.get(console.approval_options(old))
    restore(rig)
    assert rule_begin(rig, rule)["refused"]["field"] == "approval"
    assert not rig.service.pending()
    assert not rig.cable.writes
    pending = rehearse(rig, rule)
    with pytest.raises(Refused):
        console.approve(old, credential)
    approved = console.approve(pending, owner.get(console.approval_options(pending)))
    assert approved["id"] != rule["approval"]
    assert "challenge" in rule_begin(rig, rule | {"approval": approved["id"]})


def test_revoking_one_grant_retires_only_its_approvals_on_shared_subjects(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for name in ("approval-camera-notify.json", "approval-routine.json"):
        original = record(name)
        rig.service.put_approval(original)
        rig.service.put_approval(original | {"principal": READER, "id": original["id"] + "-other"})
    restore(rig)
    approvals = rig.authority.approvals()
    assert len(approvals) == 5
    assert all(("revoked" in item) == (item["principal"] == AGENT) for item in approvals)
    assert rig.service.revocations() == []


def test_shared_artifact_approval_does_not_cross_grant_restoration(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    grant_build(rig, "grant-reader.json")
    identity = evaluated(rig)
    console, owner = owner_console(rig)
    old = approve(rig, identity, console, owner)
    assert install(rig, identity, principal=READER)["refused"]["field"] == "approval"
    (review,) = rig.service.pending()
    pending = review["id"]
    other = console.approve(pending, owner.get(console.approval_options(pending)))
    assert other["subject_digest"] == identity and other["principal"] == READER
    restore(rig)
    assert install(rig, identity, old)["refused"]["field"] == "approval"
    assert other in rig.authority.approvals()
    assert not rig.cable.writes


def test_revoked_approvals_and_a_revoked_grant_cannot_be_overwritten(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant = current(rig)
    old = record("approval-rule.json")
    rig.service.put_approval(old)
    rig.service.revoke("grants", GRANT)
    with pytest.raises(ValueError, match="grant"):
        rig.service.put_grant(grant)
    with pytest.raises(ValueError, match="grant"):
        rig.authority.ask("rule", "act", AGENT, LAMP, record("rule-acting.json"))
    rig.service.set_console_grant(grant | {"revision": grant["revision"] + 1})
    with pytest.raises(ValueError, match="revoked"):
        rig.service.put_approval(old)
    with pytest.raises(ValueError, match="revision"):
        rig.service.put_grant(grant)
    assert current(rig)["revision"] == grant["revision"] + 1


def test_presence_and_a_challenge_cannot_cross_a_grant_replacement(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    console, owner = owner_console(rig)
    assert hold(rig, target, "before", on=True)["refused"]["field"] == "liveness"
    (prompt,) = rig.service.pending()
    credential = owner.get(console.approval_options(prompt["id"]))
    rig.service.confirm_presence(AGENT, target)
    asked = rig.authority.begin(
        {
            "principal": AGENT,
            "cmd": "old",
            "target": target,
            "origin": "direct",
            "args": {"on": True},
        }
    )
    proof = challenge(rig, asked)
    restore(rig)
    assert hold(rig, target, "after", on=True)["refused"]["field"] == "liveness"
    (fresh,) = rig.service.pending()
    with pytest.raises(Refused):
        console.approve(prompt["id"], credential)
    console.approve(fresh["id"], owner.get(console.approval_options(fresh["id"])))
    assert rig.authority.sign("old", proof)["refused"]["field"] == "grant"
    assert not rig.cable.writes
    assert hold(rig, target, "fresh", on=True)["state"] == "running"


def test_grant_revocation_rolls_back_if_any_approval_cannot_be_retired(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    before = rig.authority.approvals()
    rig.service.db.execute(
        "CREATE TRIGGER fail_approval BEFORE INSERT ON approvals "
        "BEGIN SELECT RAISE(ABORT, 'scripted failure'); END;"
    )
    with pytest.raises(sqlite3.IntegrityError, match="scripted failure"):
        rig.service.revoke("grants", GRANT)
    assert "revoked" not in current(rig) and not rig.service.revocations()
    assert before == rig.authority.approvals()
    assert "challenge" in rule_begin(rig, rule)


@pytest.mark.parametrize("revoked", [True, False])
def test_legacy_migration_retires_ambiguous_approvals_once(tmp_path: Path, revoked: bool) -> None:
    rig = Rig(tmp_path)
    old = record("approval-routine.json")
    other = old | {"id": old["id"] + "-other", "principal": READER}
    rig.service.put_approval(old)
    rig.service.put_approval(other)
    if revoked:
        grant = current(rig) | {"revoked": "2026-11-22T19:00:01Z"}
        rig.service.db.execute("UPDATE grants SET body=? WHERE id=?", (json.dumps(grant), GRANT))
        rig.service.db.execute("INSERT INTO revocations VALUES (?)", (GRANT,))
    rig.service.db.execute("PRAGMA user_version = 1")
    with closing(Service(tmp_path / "authority.db", rig.wall)) as service:
        approvals = {approval["id"]: approval for approval in service.console_approvals()}
        assert "revoked" in approvals[old["id"]] and approvals[other["id"]] == other
        assert ("revoked" in approvals["approval:lamp-window-1"]) == revoked
        if revoked:
            restored = record("grant.json")
            restored["revision"] += 1
            assert record_digest(restored) == restored["digest"]
            service.set_console_grant(restored)
        fresh = old | {"id": old["id"] + "-new"}
        service.record_console_approval(fresh)
    with closing(Service(tmp_path / "authority.db", rig.wall)) as twice:
        assert fresh in twice.console_approvals()
        assert other in twice.console_approvals()
