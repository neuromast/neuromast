"""TQ-1: the authority service's own grant, class, count and window checks, called directly.

The gateway's executor runs the same checks first, so these call `begin` on the authority
itself: each is the independent enforcer's refusal, not the executor's. Simulated only.
"""

from pathlib import Path
from typing import Any

from neuromast.gateway.holds import hold_cost
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import iso, parse_iso

from .rig import AGENT, THING, Rig, installed, record
from .test_authority import begin, challenge

DIMMER = f"{THING}/dimmer"


def dimmer(rig: Rig, grant_changes: dict[str, Any] | None = None, **effect: Any) -> dict[str, Any]:
    """Grant the held dimmer with `effect` members changed; return a direct request for it."""
    action = installed()["actions"]["dimmer"]
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"} | (grant_changes or {})
    grant["effects"].append(
        {
            "target": DIMMER,
            "budget_key": action["nm:site"]["budget_key"],
            "class_max": "benign",
            "holds": True,
            "max_starts_per_day": 10,
            "max_total": {"on_ms_per_day": 60000},
        }
        | effect
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, DIMMER)
    return {"principal": AGENT, "target": DIMMER, "origin": "direct", "args": {"level_pct": 20}}


def rig_in(tmp_path: Path, name: str) -> Rig:
    """A second rig in the same test, in its own folder."""
    (tmp_path / name).mkdir()
    return Rig(tmp_path / name)


def walk(rig: Rig, to: int) -> None:
    """Move the clocks to `to` with a call every 30 s, so the window never closes for idling."""
    while rig.wall.ms < to:
        rig.authority.seen(AGENT)
        rig.advance(min(30_000, to - rig.wall.ms))


def refused(asked: dict[str, Any]) -> tuple[str, str]:
    assert "refused" in asked, asked
    return asked["refused"]["reason"], asked["refused"]["field"]


def test_the_authority_refuses_a_grant_past_its_expiry(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    request = dimmer(rig, {"expires": iso(rig.wall.ms + 60_000)})
    assert "challenge" in rig.authority.begin(request | {"cmd": "d0"})
    rig.advance(60_000)
    rig.service.confirm_presence(AGENT, DIMMER)
    assert refused(rig.authority.begin(request | {"cmd": "d1"})) == ("denied", "grant")


def test_the_authority_refuses_a_class_above_the_effects_class_max(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    thing = installed()
    thing["actions"]["dimmer"]["nm:site"]["class"] = "damaging"
    rig.service.put_thing(thing)
    request = dimmer(rig, class_max="benign")
    assert refused(rig.authority.begin(request | {"cmd": "d1"})) == ("denied", "target")


def test_the_authority_admits_exactly_max_starts_per_day(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    request = dimmer(rig, max_starts_per_day=1)
    first = rig.authority.begin(request | {"cmd": "d1"})
    assert "challenge" in first, first
    assert "adm" in rig.authority.sign("d1", challenge(rig, first))
    rig.advance(5000)
    rig.service.confirm_presence(AGENT, DIMMER)
    second = rig.authority.begin(request | {"cmd": "d2"})
    assert refused(second) == ("over_budget", "max_starts_per_day")
    assert (second["refused"]["value"], second["refused"]["bound"]) == (2, 1)


def test_the_authority_refuses_a_held_output_on_an_effect_without_holds(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    request = dimmer(rig, holds=False)
    assert refused(rig.authority.begin(request | {"cmd": "d1"})) == ("denied", "holds")


def test_the_authority_admits_on_ms_per_day_to_the_millisecond(tmp_path: Path) -> None:
    action = installed()["actions"]["dimmer"]
    cost = hold_cost(action, {"level_pct": 20}, action["nm:limits"]["max_window_ms"])
    assert cost > 1
    over = rig_in(tmp_path, "over")
    request = dimmer(over, max_total={"on_ms_per_day": cost - 1})
    asked = over.authority.begin(request | {"cmd": "d1"})
    assert refused(asked) == ("over_budget", "on_ms_per_day")
    assert (asked["refused"]["value"], asked["refused"]["bound"]) == (cost, cost - 1)
    exact = rig_in(tmp_path, "exact")
    request = dimmer(exact, max_total={"on_ms_per_day": cost})
    assert "challenge" in exact.authority.begin(request | {"cmd": "d1"})


def test_the_authority_refuses_one_millisecond_past_the_armed_window(tmp_path: Path) -> None:
    until = parse_iso(record("grant.json")["effects"][0]["armed"]["until"])
    last = rig_in(tmp_path, "last")
    walk(last, until - 2000)  # room left for a 400 ms pulse
    assert "challenge" in begin(last, "c1")
    late = rig_in(tmp_path, "late")
    walk(late, until + 1)
    asked = begin(late, "c1")
    assert refused(asked) == ("denied", "armed.until")
    assert (asked["refused"]["value"], asked["refused"]["bound"]) == (iso(until + 1), iso(until))
