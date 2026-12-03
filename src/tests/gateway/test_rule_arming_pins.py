"""TQ-5: rule arming limits, input freshness, cooldown and replay's wake caps, at their edges.

These call the pure functions in `rules.py` with the fixture grant. Simulated only.
"""

from typing import Any, cast

from neuromast.gateway.records import Fact, Grant, Rule
from neuromast.gateway.rules import Timing, arm_mode, replay, usable
from neuromast.gateway.times import HOUR_MS, iso, parse_iso

from .rig import BUTTON, SOIL, record

NOW = parse_iso("2026-11-22T19:00:01Z")


def grant(**changes: Any) -> Grant:
    return cast(Grant, record("grant.json") | changes)


def rule(ref: str = BUTTON, **changes: Any) -> Rule:
    """A wake rule on one measured input that the fixture grant lets the agent arm itself."""
    made: dict[str, Any] = {
        "id": "rule:edge",
        "objective": "obj:basil",
        "author": "agent:claude-code-1",
        "label": "Button pressed",
        "inputs": [
            {"id": "b", "ref": ref, "kind": "measured", "producer": ref, "max_age_ms": 2000}
        ],
        "condition": {"input": "b", "op": "eq", "value": True},
        "hold_ms": 60000,
        "cooldown_ms": 600000,
        "effect": {"tell": {"level": "wake", "route": "route:claude-code", "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    }
    return cast(Rule, made | changes)


def test_the_fixture_rule_arms_inside_the_grant() -> None:
    assert arm_mode(rule(), grant(), 0, NOW) == ("grant", [])


def test_a_rule_expiring_one_second_past_max_expiry_is_blocked() -> None:
    limit = NOW + grant()["attention"]["max_expiry_s"] * 1000
    assert arm_mode(rule(expires=iso(limit)), grant(), 0, NOW) == ("grant", [])
    mode, why = arm_mode(rule(expires=iso(limit + 1000)), grant(), 0, NOW)
    assert (mode, why) == ("blocked", ["expires is later than the grant allows"])


def test_an_input_outside_the_grant_needs_the_console() -> None:
    other = SOIL.replace("soil_raw", "not_granted")
    assert other not in grant()["attention"]["inputs"]
    assert arm_mode(rule(other), grant(), 0, NOW) == (
        "console",
        [f"input {other} is not in the grant"],
    )


def test_a_rule_under_an_expired_grant_is_blocked() -> None:
    expired = grant(expires=iso(NOW))
    assert arm_mode(rule(), expired, 0, NOW) == (
        "blocked",
        ["the grant has expired or was revoked"],
    )
    assert arm_mode(rule(), grant(expires=iso(NOW + 1)), 0, NOW) == ("grant", [])


def fact(value: Any, at: int, ref: str = BUTTON) -> Fact:
    return cast(
        Fact,
        {
            "subject": "basil",
            "fact": "button",
            "value": value,
            "kind": "measured",
            "state": "fresh",
            "observed": iso(at),
            "produced": iso(at),
            "producer": ref,
            "journal_rev": 1,
        },
    )


def test_a_fact_one_millisecond_past_max_age_is_unusable() -> None:
    item = rule()["inputs"][0]
    seen = fact(True, NOW)
    assert usable(item, seen, NOW + item["max_age_ms"])
    assert not usable(item, seen, NOW + item["max_age_ms"] + 1)


def test_cooldown_suppresses_until_its_last_millisecond() -> None:
    for at, step in ((999, "suppress"), (1000, "fire")):
        timing = Timing(hold_ms=0, cooldown_ms=1000, after_clear_ms=0)
        assert timing.step(0, True, False) == "fire"
        assert timing.step(1, False, False) is None
        assert timing.step(at, True, False) == step


def test_replay_counts_firings_over_the_daily_wake_cap() -> None:
    quick = rule(hold_ms=0, cooldown_ms=0)
    history = {BUTTON: [fact(n % 2 == 0, NOW + n * HOUR_MS) for n in range(6)]}
    end = NOW + 6 * HOUR_MS

    def run(per_hour: int, per_day: int) -> tuple[int, int]:
        result = replay(quick, history, NOW, end, lambda at: False, (per_hour, per_day))
        return result.fired, result.collapsed

    assert run(10, 10) == (3, 0)
    assert run(10, 3) == (3, 0)
    assert run(10, 2) == (3, 1)
