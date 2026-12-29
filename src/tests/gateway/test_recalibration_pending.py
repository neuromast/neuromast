"""A recalibration stops an acting rule still waiting at the console from arming on the old
review (ATT-6, SP-20: the approval binds calibration)."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors, record_digest

from .rig import AGENT, SOIL, Rig, record, rehearse
from .test_authority import rule_begin
from .test_objectives import acting_proposal
from .test_restart_supervision import owner_console
from .test_setup import basil, point, probe

SOURCES = [SOIL, "basil/soil_raw", "basil/moisture_index", "basil/moisture_trend"]


def calibrated_rule(rig: Rig, ref: str) -> tuple[str, dict[str, Any]]:
    basil(rig)
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    cal = probe(rig, "calibrate_commit")["cal"]
    rig.gateway.tick()
    fact = rig.gateway.state.latest(ref)
    assert fact is not None and fact.get("cal") == cal
    proposal = acting_proposal()
    proposal["inputs"][0].update(ref=ref, producer=fact["producer"], kind=fact["kind"])
    proposal["condition"].update(op="gt", value=65000)
    return cal, proposal


@pytest.mark.parametrize("ref", [SOIL, "basil/moisture_index", "basil/moisture_trend"])
@pytest.mark.parametrize("approve_first", [False, True])
def test_recalibration_suspends_a_pending_acting_rule(
    tmp_path: Path, ref: str, approve_first: bool
) -> None:
    rig = Rig(tmp_path)
    old_cal, proposal = calibrated_rule(rig, ref)
    made: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
    status = {"action": "status", "id": proposal["id"]}
    assert rig.gateway.routine(AGENT, status)["state"] == "proposed"
    rehearse(rig, made["rule"])
    approval = record("approval-rule.json")
    approval["subject_digest"] = made["digest"]
    approval["producers"] = [{"ref": ref, "producer": proposal["inputs"][0]["producer"]}]
    if approve_first:  # the owner approved, but no tick has armed it yet
        rig.service.put_approval(approval)

    point(rig, "dry", 26010)
    point(rig, "moist", 25990)
    committed = probe(rig, "calibrate_commit")
    assert committed["cal"] != old_cal
    assert rig.gateway.routine(AGENT, status)["state"] == "suspended"

    if not approve_first:  # the console item queued before the recalibration
        rig.service.put_approval(approval)
    for _ in range(3):
        rig.advance(1000)
        rig.gateway.tick()
    assert rig.gateway.routine(AGENT, status)["state"] == "suspended"
    assert rig.cable.writes == 0


@pytest.mark.parametrize("ref", SOURCES)
@pytest.mark.parametrize("approve_first", [False, True])
def test_reproposal_after_recalibration_needs_a_new_gesture(
    tmp_path: Path, ref: str, approve_first: bool
) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    old_cal, proposal = calibrated_rule(rig, ref)
    ask = {"action": "propose", "rule": proposal}
    status = {"action": "status", "id": proposal["id"]}
    first: Any = rig.gateway.routine(AGENT, ask)
    rehearse(rig, first["rule"])
    (old,) = rig.service.pending()
    credential = owner.get(console.approval_options(old["id"]))
    approved_before = None
    if approve_first:
        approved_before = console.approve(old["id"], credential)
        rig.gateway.tick()
        assert rig.gateway.routine(AGENT, status)["state"] == "armed"

    point(rig, "dry", 26010)
    point(rig, "moist", 25990)
    cal = probe(rig, "calibrate_commit")["cal"]
    assert cal != old_cal and rig.gateway.routine(AGENT, status)["state"] == "suspended"

    # Re-send the same unpinned request before new measurements refresh the derived facts.
    assert "cal" not in proposal["inputs"][0]
    second: Any = rig.gateway.routine(AGENT, ask)
    assert first["digest"] != second["digest"]
    if proposal["inputs"][0]["kind"] == "measured":
        stale_report: Any = rig.gateway.routine(AGENT, {"action": "test", "id": proposal["id"]})
        assert stale_report["replay"]["samples"] > 0
        assert not stale_report["replay"]["passed"]  # Only old calibration history so far.
    if not approve_first:
        approved_before = console.approve(old["id"], credential)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.advance(1000)
    rig.gateway.tick()
    assert rig.gateway.routine(AGENT, status)["state"] == "proposed"
    assert rig.cable.writes == 0

    rehearse(rig, second["rule"])
    (pending,) = rig.service.pending()
    saved = rig.journal.last("rule", proposal["id"])
    assert saved is not None and saved.body == pending["record"] == second["rule"]
    assert old["record"] == first["rule"] and old["record"]["inputs"][0]["cal"] == old_cal
    assert pending["record"]["inputs"][0]["cal"] == cal and cal in console.page()
    assert pending["subject_digest"] == second["digest"] == record_digest(saved.body)
    assert approved_before is not None
    stale = saved.body | {"state": "armed", "approval": approved_before["id"]}
    assert rule_begin(rig, stale)["refused"]["field"] == "approval"
    draft = console.draft(pending)
    assert draft["producers"] == [
        {"ref": ref, "producer": proposal["inputs"][0]["producer"], "cal": cal}
    ]
    approved = console.approve(pending["id"], owner.get(console.approval_options(pending["id"])))
    assert approved == draft and approved["subject_digest"] == second["digest"]
    assert not errors(approved, "approval.schema.json")
    rig.gateway.tick()
    armed = rig.gateway.routine(AGENT, status)
    assert armed["state"] == "armed" and armed["approval"] == approved["id"]


@pytest.mark.parametrize("ref", SOURCES)
def test_void_or_stale_calibration_cannot_be_proposed(tmp_path: Path, ref: str) -> None:
    rig = Rig(tmp_path)
    old_cal, proposal = calibrated_rule(rig, ref)
    ask = {"action": "propose", "rule": proposal}
    assert probe(rig, "probe_replaced")["voided_cal"] == old_cal
    rig.advance(1000)
    rig.gateway.tick()
    void: Any = rig.gateway.routine(AGENT, ask)
    assert void["refused"]["field"] == "cal"
    rig.gateway.calibrate(AGENT, SOIL, [(26010, 0), (25990, 1)])
    proposal["inputs"][0]["cal"] = old_cal
    stale: Any = rig.gateway.routine(AGENT, ask)
    assert stale["refused"]["field"] == "cal"
    assert not rig.service.pending() and rig.journal.last("rule", proposal["id"]) is None
    assert rig.cable.writes == 0


@pytest.mark.parametrize("ref", SOURCES)
def test_old_unpinned_approval_cannot_arm_on_restart(tmp_path: Path, ref: str) -> None:
    rig = Rig(tmp_path)
    _, proposal = calibrated_rule(rig, ref)
    legacy = proposal | {"state": "proposed", "revision": 1, "digest": record_digest(proposal)}
    rig.journal.append("rule", legacy, key=proposal["id"])
    approval = record("approval-rule.json")
    approval["subject_digest"] = legacy["digest"]
    approval["producers"] = [{"ref": ref, "producer": proposal["inputs"][0]["producer"]}]
    rig.service.put_approval(approval)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.gateway.tick()
    status = rig.gateway.routine(AGENT, {"action": "status", "id": proposal["id"]})
    assert status["state"] == "suspended" and "approval" not in status
    assert rig.cable.writes == 0


def test_installing_a_first_calibration_suspends_only_affected_acting_rules(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    soil = acting_proposal()
    soil["id"] = "rule:soil"
    soil["inputs"][0].update(ref=SOIL, producer=SOIL)
    for rule in (soil, acting_proposal()):
        assert (
            rig.gateway.routine(AGENT, {"action": "propose", "rule": rule})["state"] == "proposed"
        )
    rig.gateway.calibrate(AGENT, SOIL, [(28000, 0), (18000, 1)])
    soil_status = rig.gateway.routine(AGENT, {"action": "status", "id": soil["id"]})
    assert soil_status["state"] == "suspended"
    button = rig.gateway.routine(AGENT, {"action": "status", "id": acting_proposal()["id"]})
    assert button["state"] == "proposed"
    assert button["digest"] == record("approval-rule.json")["subject_digest"]


def test_new_calibration_needs_a_complete_new_hold_before_the_output_starts(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    _, proposal = calibrated_rule(rig, SOIL)
    proposal["condition"]["value"] = 0  # Both calibrations qualify.
    proposal["hold_ms"] = 1000
    ask = {"action": "propose", "rule": proposal}

    def approve() -> dict[str, Any]:
        made: Any = rig.gateway.routine(AGENT, ask)
        rehearse(rig, made["rule"])
        (pending,) = rig.service.pending()
        ident = pending["id"]
        return console.approve(ident, owner.get(console.approval_options(ident)))

    old = approve()
    rig.gateway.tick()  # The condition starts its hold with the first calibration.
    assert rig.cable.writes == 0
    rig.gateway.calibrate(AGENT, SOIL, [(26010, 0), (25990, 1)])
    rig.advance(1000)
    rig.gateway.tick()  # A sample under the new calibration permits a new rehearsal.
    new = approve()
    assert new["subject_digest"] != old["subject_digest"]
    rig.gateway.tick()  # The newly armed rule starts a fresh hold.
    assert rig.cable.writes == 0
    rig.advance(1000)
    rig.gateway.tick()
    (entry,) = rig.journal.entries(kinds=("receipt",))
    assert rig.cable.writes == 1 and entry.body["approval"] == new["id"]
