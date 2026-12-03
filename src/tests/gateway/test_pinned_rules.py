"""A pinned rule spends the owner's reserve, so the agent's grant alone never arms one (ATT-1)."""

from pathlib import Path
from typing import Any

from neuromast.gateway.console import Console

from .rig import AGENT, BUTTON, Rig, record
from .test_attention import ROUTE, flicker, quick

RULE = "rule:watch"


def propose(rig: Rig, pinned: bool) -> str:
    """Propose and replay one button rule on measured inputs; return its digest."""
    objective = record("objective-propose-call.json")["objective"] | {"rules": [RULE]}
    rule: dict[str, Any] = {
        "id": RULE,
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
        "expires": "2027-01-01T00:00:00Z",
    }
    if pinned:
        rule["pinned"] = True
    rig.gateway.tick()
    made: Any = rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )
    assert "refused" not in made, made
    assert ("needs_approval" in made) == pinned
    tested: Any = rig.gateway.objective(AGENT, {"action": "test", "id": RULE})
    assert tested["replay"]["passed"], tested
    assert tested["replay"]["arm_mode"] == ("console" if pinned else "grant")
    return str(tested["digest"])


def reserve_spent(rig: Rig) -> int:
    route = rig.gateway.attention.route(ROUTE)
    assert route is not None
    return rig.journal.count("reserve", f"quota:{route['quota_account']}", 0)


def test_an_agent_pinned_rule_does_not_arm_under_the_grant(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    digest = propose(rig, pinned=True)
    asked: Any = rig.gateway.objective(AGENT, {"action": "arm", "id": RULE, "digest": digest})
    assert asked["refused"]["field"] == "approval"
    assert asked["refused"]["enforcer"] and asked["refused"]["retry"] == "after_owner"
    (waiting,) = rig.service.pending()
    assert (waiting["scope"], waiting["subject_digest"]) == ("watch", digest)
    assert [n for n in flicker(rig, 20) if n["kind"] == "wake"] == []
    assert reserve_spent(rig) == 0


def test_an_owner_approved_pinned_rule_spends_the_reserve(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    digest = propose(rig, pinned=True)
    rig.gateway.objective(AGENT, {"action": "arm", "id": RULE, "digest": digest})
    (pending,) = rig.service.pending()
    rig.service.put_approval(Console(rig.service, 8765).draft(pending))
    armed: Any = rig.gateway.objective(AGENT, {"action": "arm", "id": RULE, "digest": digest})
    assert armed["state"] == "armed" and armed["approval"] != "grant"
    wakes = [n for n in flicker(rig, 40) if n["kind"] == "wake"]
    assert len(wakes) == 2 and reserve_spent(rig) == 2
    assert rig.gateway.attention.wakes_today(ROUTE) == 0


def test_an_unpinned_rule_still_arms_under_the_grant(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    digest = propose(rig, pinned=False)
    armed: Any = rig.gateway.objective(AGENT, {"action": "arm", "id": RULE, "digest": digest})
    assert (armed["state"], armed["approval"]) == ("armed", "grant")
    assert len([n for n in flicker(rig, 40) if n["kind"] == "wake"]) == 2
    assert reserve_spent(rig) == 0
