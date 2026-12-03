"""The reserve that `blind` notes spend is the same ledger the reserve check counts."""

from pathlib import Path
from typing import Any, cast

from neuromast.gateway.attention import Attention
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import Grant, Rule

from .rig import record

ROUTE = "route:claude-code"
REGISTERED = {
    "id": ROUTE,
    "host": "claude-code",
    "delivery": "webhook",
    "liveness": "host_asserted",
    "quota_account": "claude-code-local",
    "purchase_isolated": True,
}


def test_blind_notes_spend_the_reserve_they_are_counted_against(tmp_path: Path) -> None:
    now = [1_800_000_000_000]
    journal = Journal(tmp_path / "journal.db", b"k" * 32, lambda: now[0])
    attention = Attention(journal, lambda: now[0], lambda: [REGISTERED])
    grant = cast(Grant, record("grant.json"))
    reserved = grant["attention"]["reserved_per_day"]
    blind_after = grant["attention"]["blind_after_s"] * 1000
    rule = cast(Rule, {"id": "rule:watch", "effect": {}})
    notes: list[Any] = []
    for _ in range(10):  # an input that flaps between usable and not, all day
        now[0] += blind_after + 1
        notes.append(attention.blind(rule, grant, 0, None))
        attention.blind(rule, grant, now[0], None)  # usable again: blind turns off
    journal.close()
    assert len([n for n in notes if n is not None]) == reserved


def test_a_collapse_on_a_rules_own_route_ends_with_its_summary(tmp_path: Path) -> None:
    now = [1_800_000_000_000]
    other = REGISTERED | {"id": "route:phone", "quota_account": "phone"}
    journal = Journal(tmp_path / "journal.db", b"k" * 32, lambda: now[0])
    attention = Attention(journal, lambda: now[0], lambda: [REGISTERED, other])
    grant = cast(Grant, record("grant.json"))
    grant["attention"]["routes"] = [ROUTE, "route:phone"]
    tell = {"level": "wake", "route": "route:phone", "evidence": "summary"}
    rule = cast(Rule, {"id": "rule:watch", "effect": {"tell": tell}})
    fired = [attention.occurrence(rule, grant, "fire", None, []) for _ in range(5)]
    assert [n is not None for n in fired] == [True, True, False, False, False]
    now[0] += grant["attention"]["summary_window_s"] * 1000
    (summary,) = attention.close_collapses([grant])
    journal.close()
    assert summary["kind"] == "summary"
    assert summary.get("counts") == {"fired": 0, "suppressed": 0, "collapsed": 3}
