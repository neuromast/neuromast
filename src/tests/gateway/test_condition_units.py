"""A condition's `unit` is checked against its input's unit, never ignored (ATT-7)."""

from pathlib import Path
from typing import Any, cast

from neuromast.gateway.records import Fact, Rule, errors
from neuromast.gateway.rules import holds, input_units, replay

from .rig import AGENT, SOIL, Rig, record
from .test_attention import ROUTE, quick


def rule(condition: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "rule:hot",
        "objective": "obj:basil",
        "author": AGENT,
        "label": "Hot",
        "inputs": [
            {"id": "b", "ref": SOIL, "kind": "measured", "producer": SOIL, "max_age_ms": 180000}
        ],
        "condition": condition,
        "hold_ms": 0,
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    }


def propose_and_test(rig: Rig, condition: dict[str, Any]) -> str:
    objective = record("objective-propose-call.json")["objective"] | {"rules": ["rule:hot"]}
    rig.gateway.tick()
    made: Any = rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule(condition)]}
    )
    assert "refused" not in made, made
    tested: Any = rig.gateway.objective(AGENT, {"action": "test", "id": "rule:hot"})
    return str(tested["digest"])


def test_a_condition_in_another_unit_than_its_fact_is_refused_at_arm(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    digest = propose_and_test(rig, {"input": "b", "op": "gt", "value": 30, "unit": "Cel"})
    refused: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:hot", "digest": digest}
    )
    assert refused["refused"] == {
        "reason": "bad_unit",
        "field": "condition.unit",
        "value": "Cel",
        "enforcer": "gateway",
        "retry": "never",
    }
    assert errors(refused["refused"], "refusal.schema.json") == []
    notes: list[Any] = []
    for _ in range(3):
        rig.advance(60_000)
        notes += rig.gateway.tick()
    assert notes == []


def test_a_condition_with_no_unit_arms_as_before(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    digest = propose_and_test(rig, {"input": "b", "op": "gt", "value": 30})
    armed: Any = rig.gateway.objective(AGENT, {"action": "arm", "id": "rule:hot", "digest": digest})
    assert armed["state"] == "armed"
    rig.advance(60_000)
    assert [n["kind"] for n in rig.gateway.tick()] == ["wake"]


def test_a_leaf_holds_only_in_its_facts_unit() -> None:
    leaf = {"input": "b", "op": "gt", "value": 30, "unit": "Cel"}
    assert holds(leaf, {"b": 31}, {}, {"b": "Cel"})
    assert not holds(leaf, {"b": 31}, {}, {"b": None})
    assert not holds(leaf, {"b": 31}, {}, {"b": "[degF]"})
    assert not holds(leaf, {"b": 31}, {})  # no unit known: not held
    assert holds({"input": "b", "op": "gt", "value": 30}, {"b": 31}, {}, {"b": None})
    both = {"any": [leaf, {"input": "b", "op": "gt", "value": 99}]}
    assert not holds(both, {"b": 31}, {}, {"b": "%"})


def test_a_replay_does_not_fire_a_leaf_in_another_unit() -> None:
    fact: dict[str, Any] = {
        "subject": "basil",
        "fact": "soil_raw",
        "value": 40,
        "kind": "measured",
        "state": "fresh",
        "observed": "2026-11-23T07:00:00Z",
        "produced": "2026-11-23T07:00:00Z",
        "producer": SOIL,
        "inputs": [],
        "journal_rev": 1,
    }
    made = cast(Rule, rule({"input": "b", "op": "gt", "value": 30, "unit": "Cel"}))
    start, end = 1_795_000_000_000, 1_900_000_000_000
    ran = replay(made, {SOIL: [cast(Fact, fact)]}, start, end, lambda at: False, (2, 10))
    assert ran.samples == 1 and ran.fired == 0
    with_unit = cast(Fact, fact | {"unit": "Cel"})
    assert input_units(made, {"b": with_unit}) == {"b": "Cel"}
    ran = replay(made, {SOIL: [with_unit]}, start, end, lambda at: False, (2, 10))
    assert ran.fired == 1
