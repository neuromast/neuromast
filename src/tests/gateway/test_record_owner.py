"""Another principal cannot take over a rule or objective by reusing its id (GC-3). Simulated."""

from pathlib import Path
from typing import Any

from neuromast.gateway.records import errors, record_digest

from .rig import AGENT, BUTTON, Rig, record, rehearse
from .test_attention import flicker, quick, watch
from .test_objectives import acting_proposal

OTHER = "agent:other-1"


def other_grant(rig: Rig, **changes: Any) -> None:
    base = record("grant.json")
    grant = (
        base
        | {
            "id": "grant:other-1",
            "principal": OTHER,
            "scopes": ["observe", "watch"],
            "effects": [],
            "attention": base["attention"]
            | {"min_hold_ms": 0, "min_cooldown_ms": 0, "min_blanking_ms": 0},
        }
        | changes
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})


def other_rule(ident: str, objective: str) -> dict[str, Any]:
    return {
        "id": ident,
        "objective": objective,
        "author": OTHER,
        "label": "mine now",
        "inputs": [
            {"id": "b", "ref": BUTTON, "kind": "measured", "producer": BUTTON, "max_age_ms": 2000}
        ],
        "condition": {"input": "b", "op": "eq", "value": True},
        "effect": {"tell": {"level": "read", "evidence": "none"}},
        "expires": "2027-01-01T00:00:00Z",
    }


def refused_on_id(made: Any) -> None:
    assert made["refused"]["reason"] == "denied", made
    assert (made["refused"]["field"], made["refused"]["retry"]) == ("id", "never")
    assert errors(made["refused"], "refusal.schema.json") == []


def test_another_principal_cannot_take_an_armed_notification_rule(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    other_grant(rig)
    objective = record("objective-propose-call.json")["objective"]
    objective |= {"id": "obj:other", "author": OTHER, "rules": ["rule:watch"]}
    made: Any = rig.gateway.objective(
        OTHER,
        {
            "action": "propose",
            "objective": objective,
            "rules": [other_rule("rule:watch", "obj:other")],
        },
    )
    refused_on_id(made)
    assert rig.journal.last("objective", "obj:other") is None
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "rule:watch"})
    assert (status["state"], status["rule"]["author"]) == ("armed", AGENT)
    assert [n["kind"] for n in flicker(rig, 2)] == ["wake"]


def test_another_principal_cannot_take_an_objective(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    other_grant(rig)
    objective = record("objective-propose-call.json")["objective"]
    objective |= {"author": OTHER, "rules": []}
    made: Any = rig.gateway.objective(
        OTHER, {"action": "propose", "objective": objective, "rules": []}
    )
    refused_on_id(made)
    status: Any = rig.gateway.objective(AGENT, {"action": "status", "id": "obj:basil"})
    assert status["objective"]["author"] == AGENT


def test_another_principal_cannot_take_an_approved_acting_rule(tmp_path: Path) -> None:
    rig = Rig(tmp_path, own_account=False)
    other_grant(rig, scopes=["observe", "watch", "act"], effects=record("grant.json")["effects"])
    rig.gateway.routine(AGENT, {"action": "propose", "rule": acting_proposal()})
    rehearse(rig, record("rule-acting.json"))
    rig.service.put_approval(record("approval-rule.json"))
    rig.advance(1000)
    rig.gateway.tick()
    made: Any = rig.gateway.routine(
        OTHER, {"action": "propose", "rule": acting_proposal() | {"author": OTHER}}
    )
    refused_on_id(made)
    # Nor through nm_objective, with a watch rule under the acting rule's id.
    objective = record("objective-propose-call.json")["objective"]
    objective |= {"id": "obj:other", "author": OTHER, "rules": ["rule:basil-button"]}
    made = rig.gateway.objective(
        OTHER,
        {
            "action": "propose",
            "objective": objective,
            "rules": [other_rule("rule:basil-button", "obj:other")],
        },
    )
    refused_on_id(made)
    rig.advance(1000)
    rig.gateway.tick()
    status: Any = rig.gateway.routine(AGENT, {"action": "status", "id": "rule:basil-button"})
    assert (status["state"], status["rule"]["author"]) == ("armed", AGENT)
    rig.port.plant.button = True
    rig.advance(1000)
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    assert rig.cable.writes > 0
