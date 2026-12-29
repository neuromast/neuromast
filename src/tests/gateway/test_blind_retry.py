"""A `blind` note the reserve has no room for waits for room, never drops (ATT-4)."""

from pathlib import Path
from typing import Any

from .rig import AGENT, SOIL, Rig, record
from .test_attention import ROUTE, quick


def arm(rig: Rig, rule_id: str) -> None:
    """Propose, replay and arm one soil rule under the grant."""
    objective = record("objective-propose-call.json")["objective"] | {"rules": [rule_id]}
    rule: dict[str, Any] = {
        "id": rule_id,
        "objective": "obj:basil",
        "author": AGENT,
        "label": rule_id,
        "inputs": [
            {"id": "b", "ref": SOIL, "kind": "measured", "producer": SOIL, "max_age_ms": 180000}
        ],
        "condition": {"input": "b", "op": "gt", "value": 26100},
        "hold_ms": 0,
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    }
    rig.gateway.tick()
    made: Any = rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )
    assert "refused" not in made, made
    tested: Any = rig.gateway.objective(AGENT, {"action": "test", "id": rule_id})
    assert tested["replay"]["passed"], tested
    armed: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": rule_id, "digest": tested["digest"]}
    )
    assert armed["state"] == "armed", armed


def test_a_blind_note_waits_for_the_reserve_and_is_sent_once(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig, reserved_per_day=1)
    arm(rig, "rule:one")
    arm(rig, "rule:two")
    rig.port.plant.soil = None
    notes: list[Any] = []
    for _ in range(3 * 24 * 6):  # three simulated days, every ten minutes
        rig.advance(600_000)
        notes += rig.gateway.tick()
    assert [(n["kind"], n.get("rule")) for n in notes] == [
        ("blind", "rule:one"),
        ("summary", None),
        ("blind", "rule:two"),
        ("summary", None),
        ("summary", None),
    ]
    first, day_one, second, day_two, day_three = (rig.journal.last("note", n["id"]) for n in notes)
    assert first is not None and second is not None
    assert second.at - first.at >= 24 * 3_600_000  # the reserve is one note a day
    assert rig.journal.count("reserve") == 2
    assert day_one is not None and day_two is not None and day_three is not None
    assert day_three.at - day_two.at == day_two.at - day_one.at == 24 * 3_600_000
    for status in (day_one, day_two, day_three):
        assert status.body["note"]["origin"] == "schedule"
        states = {f["fact"]: f["state"] for f in status.body["note"]["facts"]}
        assert states["soil_raw"] == "unknown"
