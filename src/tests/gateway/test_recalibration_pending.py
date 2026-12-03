"""A recalibration stops an acting rule still waiting at the console from arming on the old
review (ATT-6, SP-20: the approval binds calibration)."""

from pathlib import Path
from typing import Any

import pytest

from .rig import AGENT, SOIL, Rig, record
from .test_objectives import acting_proposal
from .test_setup import basil, point, probe


@pytest.mark.parametrize("ref", [SOIL, "basil/moisture_index", "basil/moisture_trend"])
@pytest.mark.parametrize("approve_first", [False, True])
def test_recalibration_suspends_a_pending_acting_rule(
    tmp_path: Path, ref: str, approve_first: bool
) -> None:
    rig = Rig(tmp_path)
    basil(rig)
    # The probe readings and resulting calibration are simulated.
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    old_cal = probe(rig, "calibrate_commit")["cal"]
    rig.gateway.tick()
    fact = rig.gateway.state.latest(ref)
    assert fact is not None

    proposal = acting_proposal()
    proposal["inputs"][0].update(ref=ref, producer=fact["producer"], kind=fact["kind"])
    proposal["condition"].update(op="gt", value=65000)
    made: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
    status = {"action": "status", "id": proposal["id"]}
    assert rig.gateway.routine(AGENT, status)["state"] == "proposed"
    approval = record("approval-rule.json")
    approval["subject_digest"] = made["digest"]
    approval["producers"] = [{"ref": ref, "producer": fact["producer"]}]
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
