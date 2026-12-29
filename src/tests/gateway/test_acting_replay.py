"""SP-20. An owner gesture for a measured acting rule reviews a real, inhibited rehearsal."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.console import Refused
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import errors

from .rig import AGENT, LAMP, Rig, installed, record, rehearse
from .test_artifacts import owner_console
from .test_authority import challenge, rule_begin
from .test_objectives import acting_proposal
from .test_restart_supervision import reopen

IDENT = "rule:basil-button"


def propose(rig: Rig, **changes: Any) -> Any:
    proposal = acting_proposal() | changes
    made = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
    assert "refused" not in made
    return made


def run_test(rig: Rig) -> Any:
    report = rig.gateway.routine(AGENT, {"action": "test", "id": IDENT})
    assert not errors(report, "tools/nm_routine.result.json"), report
    return report


def state(rig: Rig) -> object:
    return rig.gateway.routine(AGENT, {"action": "status", "id": IDENT})["state"]


def press(rig: Rig) -> None:
    rig.port.plant.button = True
    rig.advance(1000)
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()


def test_a_gesture_cannot_approve_an_untested_measured_rule(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, _ = owner_console(rig)
    made = propose(rig)
    (prompt,) = rig.service.pending()
    assert prompt["subject_digest"] == made["digest"] and "replay" not in prompt
    with pytest.raises(Refused, match="replay"):
        console.approval_options(prompt["id"])
    assert "nm_routine" in console.page() and "Approve act rule" not in console.page()
    with pytest.raises(ValueError, match="replay"):
        rig.service.put_approval(record("approval-rule.json"))
    press(rig)
    assert state(rig) == "proposed" and rig.cable.writes == 0


def test_an_empty_or_injected_report_cannot_replace_gateway_history(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, _ = owner_console(rig)
    made = propose(rig)
    failed = run_test(rig)["replay"]
    assert failed["samples"] == 0 and not failed["passed"]
    (prompt,) = rig.service.pending()
    with pytest.raises(Refused, match="replay"):
        console.approval_options(prompt["id"])
    forged = failed | {"passed": True, "samples": 42}
    injected: Any = rig.gateway.routine(
        AGENT, {"action": "test", "id": IDENT, "replay": forged, "replay_rev": 1}
    )
    assert injected["refused"]["field"] == "params"
    # Even a copied verdict in the private approval request has no journal binding.
    rig.authority.ask("rule", "act", AGENT, LAMP, made["rule"], replay=forged)
    with pytest.raises(Refused, match="replay"):
        console.approval_options(prompt["id"])


def test_unusable_measurements_do_not_count_as_a_successful_rehearsal(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, _ = owner_console(rig)
    button = acting_proposal()["inputs"][0]
    propose(rig, inputs=[button | {"attest": "signed"}])
    press(rig)
    replay = run_test(rig)["replay"]
    assert replay["samples"] and not replay["passed"] and replay["reasons"]
    (prompt,) = rig.service.pending()
    with pytest.raises(Refused, match="replay"):
        console.approval_options(prompt["id"])


@pytest.mark.parametrize("budget", ["starts", "duration"])
def test_over_budget_replay_does_not_allow_approval_or_emit_writes(
    tmp_path: Path, budget: str
) -> None:
    rig = Rig(tmp_path)
    console, _ = owner_console(rig)
    effect = acting_proposal()["effect"]
    if budget == "starts":
        effect["then"]["max_starts_per_day"] = 1
    else:
        effect["then"]["max_total"]["on_ms_per_day"] = 499
    propose(rig, effect=effect)
    press(rig)
    rig.port.plant.button = False
    rig.advance(1500)
    rig.gateway.tick()
    press(rig)
    replay = run_test(rig)["replay"]
    assert replay["fired"] == 2 and replay["would_exceed_budget"] and not replay["passed"]
    assert rig.cable.writes == 0
    (prompt,) = rig.service.pending()
    with pytest.raises(Refused, match="replay"):
        console.approval_options(prompt["id"])


def test_a_legacy_armed_rule_suspends_until_rehearsed_and_reapproved(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    def restart() -> None:
        # Restart both services and reload both databases, keeping the simulated device live.
        rig.close()
        rig.service = Service(tmp_path / "authority.db", rig.wall, monotonic=rig.wall)
        rig.authority = AuthorityClient(InProcess(rig.service), gateway_uid=os.getuid() + 1)
        rig.journal = Journal(tmp_path / "journal.db", b"test journal key", rig.wall)
        reopen(rig)

    legacy = record("rule-acting.json")
    rig.service.put_approval(record("approval-rule.json"))
    rig.journal.append("rule", legacy, key=IDENT)
    # A pre-upgrade database has owner approvals but no private rule review table.
    rig.service.db.execute("DROP TABLE rule_replays")
    restart()
    console, owner = owner_console(rig)
    press(rig)
    assert state(rig) == "suspended" and rig.cable.writes == 0
    assert rule_begin(rig, legacy)["refused"]["field"] == "replay"
    made = propose(rig)
    report = run_test(rig)
    assert report["digest"] == made["digest"] == legacy["digest"]
    assert report["replay"]["passed"] and report["replay"]["outputs_inhibited"]
    entry = rig.journal.last("acting_replay", IDENT)
    assert entry is not None and entry.rev == report["journal_rev"]
    assert entry.body == {"digest": report["digest"], "replay": report["replay"]}
    press(rig)
    assert state(rig) == "proposed" and rig.cable.writes == 0
    (prompt,) = rig.service.pending()
    assert rig.gateway.describe(AGENT, {})["approvals_pending"] == [
        {"kind": "rule", "subject": IDENT, "where": "console"}
    ]
    approval = console.approve(prompt["id"], owner.get(console.approval_options(prompt["id"])))
    assert approval["subject_digest"] == made["digest"] and approval["id"] != legacy["approval"]
    assert rig.gateway.describe(AGENT, {})["approvals_pending"] == []
    restart()
    press(rig)
    assert state(rig) == "armed" and rig.cable.writes == 1


def test_an_owner_gesture_does_not_transfer_to_a_later_replay(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    propose(rig)
    press(rig)
    original = run_test(rig)
    (prompt,) = rig.service.pending()
    response = owner.get(console.approval_options(prompt["id"]))
    repeated = run_test(rig)
    assert original["replay"] == repeated["replay"]
    assert original["journal_rev"] < repeated["journal_rev"]
    with pytest.raises(Refused):
        console.approve(prompt["id"], response)
    assert rig.cable.writes == 0


@pytest.mark.parametrize("lost", ["missing", "failed", "entry", "budget"])
def test_authority_rechecks_the_review_when_it_signs(tmp_path: Path, lost: str) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    rule = record("rule-acting.json")
    pending = rehearse(rig, rule)
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    proof = challenge(rig, rule_begin(rig, rule | {"approval": approval["id"]}))
    if lost == "missing":
        rig.service.db.execute("DELETE FROM rule_replays WHERE id = ?", (approval["id"],))
    else:
        review = rig.authority.rule_replay(approval["id"])
        assert review is not None
        if lost == "failed":
            review["replay"]["passed"] = False
        elif lost == "entry":
            del review["replay_entry"]
        else:
            review["replay"]["would_exceed_budget"] = True
        rig.service.db.execute(
            "UPDATE rule_replays SET body = ? WHERE id = ?", (json.dumps(review), approval["id"])
        )
    assert rig.authority.sign("r1", proof)["refused"]["field"] == "replay"
    press(rig)
    assert state(rig) == "proposed" and rig.cable.writes == 0


def test_identical_counts_and_revision_in_a_different_history_cannot_arm(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    propose(rig)
    press(rig)
    run_test(rig)
    (prompt,) = rig.service.pending()
    approval = console.approve(prompt["id"], owner.get(console.approval_options(prompt["id"])))
    original = rig.journal.last("acting_replay", IDENT)
    assert original and original.digest == prompt["replay_entry"]
    # Model a valid, different local journal restored beside the authority database.
    entries = rig.journal.entries()
    rig.journal.close()
    rig.journal = Journal(tmp_path / "other.db", b"test journal key", rig.wall)
    for entry in entries:
        rig.journal.append(entry.kind, entry.body, key=entry.key)
    copied = rig.journal.last("acting_replay", IDENT)
    assert copied and copied.rev == original.rev and copied.body == original.body
    assert rig.journal.verify() and copied.digest != original.digest
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    press(rig)
    assert state(rig) == "proposed" and rig.cable.writes == 0
    assert approval in rig.authority.approvals()


@pytest.mark.parametrize("kind", ["inferred", "computed"])
def test_rules_without_measurements_keep_their_local_approval_path(
    tmp_path: Path, kind: str
) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    item = acting_proposal()["inputs"][0] | {"kind": kind}
    made = propose(rig, inputs=[item])
    rig.gateway.tick()
    assert state(rig) == "proposed"
    (prompt,) = rig.service.pending()
    assert "replay" not in prompt
    approval = console.approve(prompt["id"], owner.get(console.approval_options(prompt["id"])))
    assert approval["subject_digest"] == made["digest"]
    press(rig)
    assert state(rig) == "armed"
    assert rig.cable.writes == 0  # The actual measured button is not that kind of input.


@pytest.mark.parametrize("direction", ["towards", "unknown", "towards_if", "unqualified"])
def test_only_statically_qualified_towards_safe_operations_can_skip_replay(
    tmp_path: Path, direction: str
) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:type"] = "run"
    site = action["nm:site"]
    site["qual"] = {} if direction == "unqualified" else {"cancel": "qual:test"}
    site["direction"] = {"cancel": "towards"}
    if direction == "towards_if":
        site["direction"]["cancel"] = {
            "towards_if": [{"ref": "button", "op": "eq", "value": False}]
        }
    elif direction == "unknown":
        site["direction"]["cancel"] = "unknown"
    rig.link.description = description
    rig.service.put_thing(description)
    effect = acting_proposal()["effect"]
    effect["then"]["args"] = {"op": "cancel", "of": "start-1"}
    made = propose(rig, effect=effect)
    (prompt,) = rig.service.pending()
    if direction == "towards":
        approval = console.approve(prompt["id"], owner.get(console.approval_options(prompt["id"])))
        assert approval["subject_digest"] == made["digest"]
        rig.gateway.tick()
        assert state(rig) == "armed"
    else:
        with pytest.raises(Refused, match="replay"):
            console.approval_options(prompt["id"])
    assert rig.cable.writes == 0
