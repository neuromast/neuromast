"""TQ-5: the route checks before a wake or a reserve, and the edge of the collapse window.

These drive `Attention` directly on its own journal, with a hand-set clock and the owner's
route registry as a list. Simulated only.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from neuromast.gateway.attention import ALLOWANCE, Attention
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import Grant, Rule

from .rig import Wall, record

ROUTE = "route:claude-code"
OTHER = "route:second"


def registered(ident: str = ROUTE, **changes: Any) -> dict[str, Any]:
    route: dict[str, Any] = record("describe-routes.json")["routes"][0]
    return route | {"id": ident, "quota_account": ident} | changes


class Desk:
    """An `Attention` over its own journal, its clock and a route registry a test edits."""

    def __init__(self, tmp_path: Path) -> None:
        self.wall = Wall(1_800_000_000_000)
        self.registry = [registered()]
        self.journal = Journal(tmp_path / "journal.db", b"test journal key", self.wall)
        self.attention = Attention(self.journal, self.wall, lambda: self.registry)


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    made = Desk(tmp_path)
    yield made
    made.journal.close()


def grant() -> Grant:
    return cast(Grant, record("grant.json"))


def rule() -> Rule:
    return cast(
        Rule,
        {
            "id": "rule:watch",
            "objective": "obj:basil",
            "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        },
    )


def test_a_wake_on_a_route_not_purchase_isolated_is_suppressed(desk: Desk) -> None:
    assert desk.attention.occurrence(rule(), grant(), "fire", None, []) is not None
    desk.registry = [registered(purchase_isolated=False)]
    assert desk.attention.occurrence(rule(), grant(), "fire", None, []) is None
    last = desk.journal.last("occurrence", "rule:watch")
    assert last is not None and last.body["state"] == "suppressed"


def test_a_reserve_needs_a_route_in_the_grant(desk: Desk) -> None:
    desk.registry = [registered(), registered(OTHER)]
    assert OTHER not in grant()["attention"]["routes"]
    assert not desk.attention.reserve(grant(), OTHER, ALLOWANCE, "occ:other")
    assert desk.attention.reserve(grant(), ROUTE, ALLOWANCE, "occ:granted")


@pytest.mark.parametrize("delivery", ["read", "push", "webhook"])
def test_a_reserve_needs_a_polled_route(desk: Desk, delivery: str) -> None:
    desk.registry = [registered(delivery=delivery)]
    assert not desk.attention.reserve(grant(), ROUTE, ALLOWANCE, "occ:unpolled")
    assert desk.journal.count(ALLOWANCE) == 0


def test_a_collapse_window_closes_at_its_end_and_not_a_millisecond_before(desk: Desk) -> None:
    allowance = grant()["attention"]["wakes_per_hour"]
    for _ in range(allowance):
        assert desk.attention.occurrence(rule(), grant(), "fire", None, []) is not None
    opened_at = desk.wall.ms
    assert desk.attention.occurrence(rule(), grant(), "fire", None, []) is None
    end = opened_at + grant()["attention"]["summary_window_s"] * 1000
    desk.wall.ms = end - 1
    assert desk.attention.close_collapses([grant()]) == []
    desk.wall.ms = end
    (summary,) = desk.attention.close_collapses([grant()])
    assert summary["kind"] == "summary" and summary.get("counts", {}).get("collapsed") == 1
