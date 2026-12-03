"""A rule's lifecycle cannot reset its timing, skip its arming checks or stop the loop."""

from pathlib import Path
from typing import Any

from neuromast.gateway.gateway import Gateway

from .rig import AGENT, BUTTON, Rig, record
from .test_attention import ROUTE, quick, watch


def _propose_summary(rig: Rig, every: str) -> Any:
    objective = record("objective-propose-call.json")["objective"] | {"rules": ["rule:sum"]}
    rule = {
        "id": "rule:sum",
        "objective": "obj:basil",
        "author": AGENT,
        "label": "Summary",
        "inputs": [
            {"id": "b", "ref": BUTTON, "kind": "measured", "producer": BUTTON, "max_age_ms": 2000}
        ],
        "hold_ms": 0,
        "cooldown_ms": 0,
        "schedule": {"every": every},
        "effect": {"tell": {"level": "summary", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    }
    rig.gateway.tick()
    return rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )


def test_a_schedule_that_is_not_a_duration_is_refused_at_propose(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    assert "refused" not in _propose_summary(rig, "PT1H")
    for every in ("soon", "PT0S"):
        made = _propose_summary(rig, every)
        assert made.get("refused", {}).get("reason") == "denied", made
    rig.gateway.tick()  # nothing armed can stop the loop


def _held_button(rig: Rig, seconds: int) -> list[Any]:
    rig.port.plant.button = True
    notes: list[Any] = []
    for _ in range(seconds):
        rig.advance(1000)
        notes += rig.gateway.tick()
    return notes


def test_rearming_does_not_reset_the_cooldown(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig, cooldown_ms=600_000)
    digest = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:watch"})["digest"]
    notes = _held_button(rig, 1)
    for _ in range(4):
        rig.gateway.objective(AGENT, {"action": "arm", "id": "rule:watch", "digest": digest})
        notes += _held_button(rig, 1)
    assert [n["kind"] for n in notes] == ["wake"]


def test_a_restart_does_not_reset_the_cooldown(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig, cooldown_ms=600_000)
    notes = _held_button(rig, 1)
    rig.port.plant.button = False
    rig.advance(1000)
    rig.gateway.tick()
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    notes += _held_button(rig, 2)
    assert [n["kind"] for n in notes] == ["wake"]


def test_a_retired_rule_cannot_be_paused_and_resumed_back_to_armed(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    rig.gateway.objective(AGENT, {"action": "retire", "id": "rule:watch"})
    paused: Any = rig.gateway.objective(AGENT, {"action": "pause", "id": "rule:watch"})
    assert "refused" in paused
    resumed: Any = rig.gateway.objective(AGENT, {"action": "resume", "id": "rule:watch"})
    assert "refused" in resumed
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:watch"})
    assert status["state"] == "retired"


def test_resume_runs_the_arming_checks_again(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    rig.gateway.objective(AGENT, {"action": "pause", "id": "rule:watch"})
    quick(rig, max_rules=0)  # the owner tightened the grant while it was paused
    resumed: Any = rig.gateway.objective(AGENT, {"action": "resume", "id": "rule:watch"})
    assert "refused" in resumed, resumed
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:watch"})
    assert status["state"] == "paused"


def test_an_expiry_that_is_not_a_time_is_refused_before_anything_is_saved(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    objective = record("objective-propose-call.json")["objective"] | {"rules": ["rule:bad"]}
    rule = {
        "id": "rule:bad",
        "objective": "obj:basil",
        "author": AGENT,
        "label": "Button pressed",
        "inputs": [
            {"id": "b", "ref": BUTTON, "kind": "measured", "producer": BUTTON, "max_age_ms": 2000}
        ],
        "condition": {"input": "b", "op": "eq", "value": True},
        "hold_ms": 0,
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-13-45T99:00:00Z",
    }
    made: Any = rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )
    assert made["refused"]["reason"] == "denied", made
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:bad"})
    assert "refused" in status
