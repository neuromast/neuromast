"""An objective's `expires` ends it (GC-5; spec 5.3). Simulated only."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.times import iso

from .rig import AGENT, Rig, record


def proposal(expires: str) -> dict[str, Any]:
    call = record("objective-propose-call.json")
    call["objective"]["expires"] = expires
    return call


@pytest.mark.parametrize("expires", ["2027-13-45T99:00:00Z", "2026-11-22T19:00:00Z"])
def test_an_expiry_that_is_not_a_later_time_is_refused_before_anything_is_saved(
    tmp_path: Path, expires: str
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    before = rig.journal.head()
    made: Any = rig.gateway.objective(AGENT, proposal(expires))
    assert made["refused"]["field"] == "objective.expires", made
    assert rig.journal.head() == before
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert "refused" in status


def test_an_active_objective_expires_at_its_time_and_stays_expired(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    made: Any = rig.gateway.objective(AGENT, proposal(iso(rig.wall.ms + 60_000)))
    digest = made["objective"]["digest"]
    arm = {"action": "arm", "id": "obj:basil", "digest": digest}
    armed: Any = rig.gateway.objective(AGENT, arm)
    assert armed["state"] == "active"
    rig.advance(59_000)
    rig.gateway.tick()
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert status["state"] == "active"
    rig.advance(1_000)
    rig.gateway.tick()
    status = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert status["state"] == "expired"
    rearmed: Any = rig.gateway.objective(AGENT, arm | {"digest": status["digest"]})
    assert rearmed["refused"]["reason"] == "expired", rearmed
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.gateway.tick()
    status = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert status["state"] == "expired"


def test_a_paused_objective_expires_too_and_cannot_resume(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    made: Any = rig.gateway.objective(AGENT, proposal(iso(rig.wall.ms + 60_000)))
    arm = {"action": "arm", "id": "obj:basil", "digest": made["objective"]["digest"]}
    rig.gateway.objective(AGENT, arm)
    rig.gateway.objective(AGENT, {"action": "pause", "id": "obj:basil"})
    rig.advance(60_000)
    rig.gateway.tick()
    resumed: Any = rig.gateway.objective(AGENT, {"action": "resume", "id": "obj:basil"})
    assert resumed["refused"]["field"] == "state", resumed
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert status["state"] == "expired"
