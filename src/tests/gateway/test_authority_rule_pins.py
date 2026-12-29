"""TQ-1: the authority's own checks on an acting rule, called directly. Simulated only."""

from pathlib import Path
from typing import Any

from neuromast.gateway.records import record_digest
from neuromast.gateway.times import iso

from .rig import Rig, record, rehearse
from .test_authority import acting, rule_begin


def test_a_rule_write_must_carry_exactly_the_approved_args(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    assert rule["effect"]["then"]["args"] == {"for_ms": 250}
    refused = rule_begin(rig, rule, for_ms=400)["refused"]
    assert (refused["reason"], refused["field"]) == ("denied", "args")


def test_a_tuned_value_above_its_range_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    top = rule["tunable"]["cooldown_ms"]["max"]
    assert "challenge" in rule_begin(rig, rule | {"tuned": {"cooldown_ms": top}})
    refused = rule_begin(rig, rule | {"tuned": {"cooldown_ms": top + 1}})["refused"]
    assert (refused["reason"], refused["field"], refused["value"]) == (
        "out_of_range",
        "cooldown_ms",
        top + 1,
    )


def test_an_expired_rule_is_refused_under_a_live_approval(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule: dict[str, Any] = record("rule-acting.json")
    rule["expires"] = iso(rig.wall.ms + 60_000)
    rule["digest"] = record_digest(rule)
    rehearse(rig, rule)
    rig.service.put_approval(record("approval-rule.json") | {"subject_digest": rule["digest"]})
    assert "challenge" in rule_begin(rig, rule)
    rig.advance(60_000)
    refused = rule_begin(rig, rule)["refused"]
    assert (refused["reason"], refused["field"]) == ("denied", "approval")
