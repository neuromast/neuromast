"""The closed rule grammar, its timing, replay and the arming checks against a grant."""

from typing import Any, cast

from neuromast.gateway.records import Fact, Grant, Rule, record_digest
from neuromast.gateway.rules import Timing, arm_mode, check, current_values, holds, replay, usable
from neuromast.gateway.times import parse_iso

from .rig import record, regrant

NOW = parse_iso("2026-11-23T07:10:00Z")


def proposal() -> dict[str, Any]:
    return record("objective-propose-call.json")["rules"][0]


def rule(**changes: Any) -> Rule:
    made = record("rule-notify.json") | changes
    return cast(Rule, made | {"digest": record_digest(made)})


def fact(value: object, at_ms: int, **changes: Any) -> Fact:
    made: dict[str, Any] = {
        "subject": "basil",
        "fact": "soil_raw",
        "value": value,
        "kind": "measured",
        "state": "fresh",
        "observed": f"2026-11-23T{at_ms // 3_600_000:02d}:{at_ms // 60_000 % 60:02d}:00Z",
        "produced": "2026-11-23T00:00:00Z",
        "producer": "urn:nm:thing:31b611ee33e02a2d/soil_raw",
        "cal": "cal:3#a1c9",
        "attest": "vouched",
        "journal_rev": 1,
    }
    return cast(Fact, made | changes)


def test_a_rule_naming_an_operation_is_refused_by_the_grammar() -> None:
    bad = proposal() | {"effect": {"then": {"target": "urn:nm:thing:31b611ee33e02a2d/lamp"}}}
    assert check(bad, acting=False)
    assert check(proposal() | {"operation": "write"}, acting=False)
    assert check(proposal(), acting=False) == []


def test_a_condition_on_an_undeclared_input_is_refused() -> None:
    bad = proposal() | {"condition": {"input": "x", "op": "gt", "value": 1}}
    assert "input x is not declared" in check(bad, acting=False)


def test_a_tunable_value_must_name_a_condition_leaf() -> None:
    acting = record("rule-acting.json")
    shaped = {
        k: v
        for k, v in acting.items()
        if k not in ("revision", "digest", "state", "approval", "tuned")
    }
    assert check(shaped, acting=True) == []
    wrong = shaped | {"tunable": {"value:nope": {"min": 0, "max": 1}}}
    assert "tunable value:nope names no condition leaf" in check(wrong, acting=True)


def test_comparisons_follow_the_grammar() -> None:
    condition = {
        "any": [{"input": "s", "op": "gt", "value": 10}, {"input": "b", "op": "eq", "value": True}]
    }
    assert holds(condition, {"s": 11}, {})
    assert holds(condition, {"b": True}, {})
    assert not holds(condition, {"s": 10, "b": False}, {})
    assert not holds({"input": "s", "op": "gt", "value": 1}, {"s": "text"}, {})
    assert not holds({"all": [{"input": "s", "op": "gt", "value": 1}]}, {}, {})
    assert holds({"id": "dry", "input": "s", "op": "gt", "value": 1}, {"s": 5}, {"value:dry": 4})


def test_an_input_is_unusable_when_stale_unknown_or_of_another_kind() -> None:
    item = rule()["inputs"][0]
    at = NOW - 60_000
    assert usable(item, fact(1, 0, observed="2026-11-23T07:09:00Z"), NOW)
    assert not usable(item, fact(1, 0, observed="2026-11-23T07:00:00Z"), NOW)
    assert not usable(item, fact(None, 0, state="unknown", observed="2026-11-23T07:09:00Z"), at)
    assert not usable(item, fact(1, 0, kind="inferred", observed="2026-11-23T07:09:00Z"), NOW)
    assert not usable(item, fact(1, 0, cal="cal:4#0000", observed="2026-11-23T07:09:00Z"), NOW)
    assert not usable(item, fact(1, 0, attest="none", observed="2026-11-23T07:09:00Z"), NOW)
    assert not usable(item, None, NOW)


def test_a_fact_from_another_producer_never_feeds_a_rule_live_or_in_replay() -> None:
    dry = rule(hold_ms=0, cooldown_ms=0, rearm={"after_clear_ms": 0})
    item = dry["inputs"][0]
    other = "urn:nm:thing:ffffffffffffffff/soil_raw"  # the same subject and fact, another device
    imposter = fact(26200, 0, observed="2026-11-23T07:09:00Z", producer=other)
    assert not usable(item, imposter, NOW)
    assert current_values(dry, {"s": imposter}, NOW) == {}
    history = {item["ref"]: [fact(26200, m * 60_000, producer=other) for m in range(3)]}
    assert replay(dry, history, 0, NOW, lambda _: False, (10, 10)).fired == 0


def test_a_rule_fires_once_after_its_hold_then_waits_to_rearm() -> None:
    timing = Timing(hold_ms=100, cooldown_ms=0, after_clear_ms=50)
    assert timing.step(0, True, False) is None
    assert timing.due() == 100
    assert timing.step(100, True, False) == "fire"
    assert timing.step(200, True, False) is None
    assert timing.step(300, False, False) is None
    assert timing.step(320, True, False) is None  # cleared for 20 ms only
    assert timing.step(330, False, False) is None
    assert timing.step(400, False, False) is None
    assert timing.step(401, True, False) is None
    assert timing.step(501, True, False) == "fire"


def test_a_firing_inside_cooldown_or_blanking_is_suppressed() -> None:
    timing = Timing(hold_ms=0, cooldown_ms=1000, after_clear_ms=0)
    assert timing.step(0, True, False) == "fire"
    assert timing.step(10, False, False) is None
    assert timing.step(20, True, False) == "suppress"
    assert timing.step(30, False, False) is None
    assert timing.step(2000, True, True) == "suppress"
    assert timing.step(2010, False, False) is None
    assert timing.step(2020, True, False) == "fire"


def test_replay_counts_firings_and_what_the_wake_budget_would_collapse() -> None:
    dry = rule(hold_ms=0, cooldown_ms=0, rearm={"after_clear_ms": 0})
    history = {
        dry["inputs"][0]["ref"]: [
            fact(v, m * 60_000) for m, v in enumerate([26200, 1, 26200, 1, 26200])
        ]
    }
    ran = replay(dry, history, 0, NOW, lambda _: False, (2, 6))
    assert (ran.samples, ran.fired, ran.suppressed, ran.collapsed) == (5, 3, 0, 1)


def test_replay_honours_the_hold_between_samples() -> None:
    held = rule(hold_ms=90_000, cooldown_ms=0, rearm={"after_clear_ms": 0})
    ref = held["inputs"][0]["ref"]
    history = {ref: [fact(26200, 0, valid_until="2026-11-23T01:00:00Z"), fact(26200, 3 * 60_000)]}
    ran = replay(held, history, 0, NOW, lambda _: False, (10, 10))
    assert ran.fired == 1 and ran.fires == [parse_iso("2026-11-23T00:01:30Z")]


def test_a_measured_rule_inside_the_grant_arms_by_the_grant() -> None:
    grant = cast(Grant, record("grant.json"))
    assert arm_mode(rule(), grant, 0, NOW) == ("grant", [])


def test_a_computed_input_needs_the_console() -> None:
    grant = cast(Grant, record("grant.json"))
    computed = rule(inputs=[rule()["inputs"][0] | {"kind": "computed"}])
    mode, reasons = arm_mode(computed, grant, 0, NOW)
    assert mode == "console" and reasons == ["input s is computed, not measured"]


def test_looser_timing_than_the_grant_is_blocked() -> None:
    grant = cast(Grant, regrant(record("grant.json"), max_rules=1))
    mode, reasons = arm_mode(rule(hold_ms=1000, cooldown_ms=1000), grant, 1, NOW)
    assert mode == "blocked"
    assert reasons == [
        "hold_ms is below the grant's 60000",
        "cooldown_ms is below the grant's 600000",
        "the grant allows 1 armed rules",
    ]


def test_an_unregistered_route_is_blocked() -> None:
    grant = cast(Grant, record("grant.json"))
    tell = {"tell": {"level": "wake", "route": "route:elsewhere", "evidence": "summary"}}
    assert arm_mode(rule(effect=tell), grant, 0, NOW)[0] == "blocked"
