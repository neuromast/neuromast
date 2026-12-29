"""Objectives and rules through the Gateway API: replay before arming, the console, edits."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import ScopeError
from neuromast.gateway.records import errors

from ..support import THING
from .rig import AGENT, LAMP, READER, SOIL, Rig, record, regrant, rehearse


def propose(rig: Rig, **rule_changes: Any) -> Any:
    call = record("objective-propose-call.json")
    call["rules"][0] |= rule_changes
    rig.gateway.tick()
    return rig.gateway.objective(AGENT, call)


def result(value: object) -> None:
    assert errors(value, "tools/nm_objective.result.json") == []


def test_a_proposal_gets_revisions_digests_and_the_proposed_state(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    made = propose(rig)
    result(made)
    assert made["objective"]["digest"] == record("objective.json")["digest"]
    assert made["rules"][0]["digest"] == record("rule-notify.json")["digest"]
    assert (made["objective"]["state"], made["rules"][0]["revision"]) == ("proposed", 1)
    assert "needs_approval" not in made


def test_a_rule_arms_only_after_a_replay_of_its_digest(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    digest = propose(rig)["rules"][0]["digest"]
    early: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": digest}
    )
    result(early)
    assert early["refused"]["field"] == "replay"
    tested: Any = rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    result(tested)
    assert tested["replay"]["arm_mode"] == "grant" and tested["state"] == "tested"
    armed: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": digest}
    )
    result(armed)
    assert (armed["state"], armed["approval"]) == ("armed", "grant")


def test_arming_an_old_digest_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    propose(rig)
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    stale: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": "sha256:" + "0" * 64}
    )
    assert stale["refused"]["reason"] == "stale_revision"


@pytest.mark.parametrize("why", ["model_health", "model_replaced"])
def test_a_blind_model_returns_a_valid_watch_refusal(tmp_path: Path, why: str) -> None:
    rig = Rig(tmp_path)
    producer = "model:sha256:" + "a" * 64
    item = record("rule-notify.json")["inputs"][0]
    item.pop("cal")
    item.update(ref="basil/model_check", kind="inferred", producer=producer)
    rule = propose(rig, inputs=[item])["rules"][0]
    rig.gateway.state.blind_models(SOIL, "basil", "model_check", {producer}, why=why)
    answer: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": rule["id"], "digest": rule["digest"]}
    )
    result(answer)
    refusal = answer["refused"]
    assert (refusal["reason"], refusal["field"]) == ("prereq", "health")
    assert refusal["retry"] == "later" and refusal["retry_after_ms"] > 0
    assert not rig.service.pending() and rig.cable.writes == 0


def test_a_computed_input_waits_for_a_watch_approval_at_the_console(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    computed = record("rule-notify.json")["inputs"][0] | {"kind": "computed"}
    made = propose(rig, inputs=[computed])
    assert made["needs_approval"][0]["where"] == "console"
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    digest = made["rules"][0]["digest"]
    asked: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": digest}
    )
    assert asked["refused"]["field"] == "approval"
    card: Any = rig.gateway.describe(AGENT, {})
    assert card["approvals_pending"] == [
        {"kind": "rule", "subject": "rule:basil-dry", "where": "console"}
    ]
    (waiting,) = rig.service.pending()
    assert waiting["subject_digest"] == digest and waiting["scope"] == "watch"


def test_an_objective_from_another_author_or_subject_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    call = record("objective-propose-call.json")
    call["objective"]["subjects"] = ["tomato"]
    refused: Any = rig.gateway.objective(AGENT, call)
    assert refused["refused"]["field"] == "objective.subjects"


def test_an_unsupported_builder_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    call = record("objective-propose-call.json")
    call["objective"]["maintain"] = [{"fact": "wet_for", "builder": "duration_in_state@1"}]
    refused: Any = rig.gateway.objective(AGENT, call)
    result(refused)
    assert refused["refused"]["reason"] == "unsupported"


def test_pause_resume_and_retire(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    digest = propose(rig)["rules"][0]["digest"]
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    rig.gateway.objective(AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": digest})
    states = [
        rig.gateway.objective(AGENT, {"action": a, "id": "rule:basil-dry"})["state"]
        for a in ("pause", "resume", "retire")
    ]
    assert states == ["paused", "armed", "retired"]
    again: Any = rig.gateway.objective(AGENT, {"action": "resume", "id": "rule:basil-dry"})
    assert again["refused"]["field"] == "state"


def test_a_rule_naming_an_old_calibration_is_suspended(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.service.put_grant(regrant(record("grant.json"), min_hold_ms=0, min_cooldown_ms=0))
    item = record("rule-notify.json")["inputs"][0] | {"cal": "cal:1#0000"}
    digest = propose(rig, inputs=[item])["rules"][0]["digest"]
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    rig.gateway.objective(AGENT, {"action": "arm", "id": "rule:basil-dry", "digest": digest})
    rig.gateway.calibrate(AGENT, SOIL, [(28000, 0.0), (18000, 1.0)])
    rig.advance(1000)
    rig.gateway.tick()
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:basil-dry"})
    assert status["state"] == "suspended"


def acting_proposal() -> dict[str, Any]:
    rule = record("rule-acting.json")
    return {
        k: v
        for k, v in rule.items()
        if k not in ("revision", "digest", "state", "approval", "tuned")
    }


def routine(value: object) -> None:
    assert errors(value, "tools/nm_routine.result.json") == []


def test_the_button_blinks_the_lamp_by_an_approved_rule(tmp_path: Path) -> None:
    rig = Rig(tmp_path, own_account=False)  # a rule's authority is the owner's approval
    made: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": acting_proposal()})
    routine(made)
    assert (made["digest"], made["where"]) == (
        record("approval-rule.json")["subject_digest"],
        "console",
    )
    rig.port.plant.button = True
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    assert rig.cable.writes == 0  # not approved: nothing acts
    rehearse(rig, made["rule"])
    rig.service.put_approval(record("approval-rule.json"))  # as the console records it
    rig.advance(1000)
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    status: Any = rig.gateway.routine(AGENT, {"action": "status", "id": "rule:basil-button"})
    routine(status)
    assert (status["state"], status["approval"]) == ("armed", "approval:basil-button-1")
    (entry,) = rig.journal.entries(kinds=("receipt",))
    assert entry.body["origin"] == "rule" and entry.body["approval"] == "approval:basil-button-1"
    assert entry.body["outcome"]["state"] == "running" and rig.cable.writes == 1


def test_an_edited_acting_rule_inherits_no_approval(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rehearse(rig, record("rule-acting.json"))
    rig.service.put_approval(record("approval-rule.json"))
    edited = acting_proposal()
    edited["effect"]["then"]["args"] = {"for_ms": 300}
    rig.gateway.routine(AGENT, {"action": "propose", "rule": edited})
    rig.gateway.tick()
    status: Any = rig.gateway.routine(AGENT, {"action": "status", "id": "rule:basil-button"})
    assert status["state"] == "proposed"


def test_a_retune_stays_inside_the_approved_range(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    digest = rig.gateway.routine(AGENT, {"action": "propose", "rule": acting_proposal()})["digest"]
    inside: Any = rig.gateway.routine(
        AGENT,
        {
            "action": "retune",
            "id": "rule:basil-button",
            "digest": digest,
            "tuned": {"cooldown_ms": 5000},
        },
    )
    routine(inside)
    assert (inside["digest"], inside["tuned"]) == (digest, {"cooldown_ms": 5000})
    outside: Any = rig.gateway.routine(
        AGENT,
        {
            "action": "retune",
            "id": "rule:basil-button",
            "digest": digest,
            "tuned": {"cooldown_ms": 500},
        },
    )
    routine(outside)
    assert (outside["refused"]["reason"], outside["refused"]["bound"]) == (
        "out_of_range",
        {"min": 1000, "max": 10000},
    )


def test_the_first_connection_card_follows_its_schema(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    card: Any = rig.gateway.describe(AGENT, {"what": "thing", "id": THING})
    assert errors(card, "tools/nm_describe.result.json") == []
    assert card["thing_state"] == {
        "health": "ok",
        "boot": "b1",
        "rev": 1,
        "latched": [],
        "inhibited": [],
    }
    assert card["left"]["effects"] == [
        {"target": LAMP, "starts_left": 40, "armed_until": "2026-11-22T19:15:00Z"}
    ]


def test_a_principal_without_the_scope_is_not_served(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert rig.gateway.scopes("agent:nobody") == []
    with pytest.raises(ScopeError):
        rig.gateway.observe("agent:nobody", {"mode": "snapshot"})
    with pytest.raises(ScopeError):
        rig.gateway.objective(READER, {"action": "status", "id": "obj:basil"})
