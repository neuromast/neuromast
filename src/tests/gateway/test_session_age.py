"""EXD-2: a session held past 2^31 ms (24.86 days) still dates its samples now. Simulated only."""

from pathlib import Path

import pytest

from neuromast.contract.ticks import wrap
from neuromast.gateway.times import parse_iso

from .rig import SOIL, Rig

DAY_MS = 86_400_000


@pytest.mark.parametrize("days", [26, 60])
def test_a_long_session_stamps_new_samples_now_and_keeps_facts_fresh(
    tmp_path: Path, days: int
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    boot = rig.session.boot
    for _ in range(days):
        rig.advance(DAY_MS)
        rig.gateway.tick()
        fact = rig.gateway.state.latest(SOIL)
        assert fact is not None
        assert abs(parse_iso(str(fact["observed"])) - rig.wall.ms) <= 1000
        assert fact["state"] == "fresh"
    assert rig.session.boot == boot and not rig.link.lost  # one session throughout


def test_moving_the_anchor_keeps_every_tick_where_it_was(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    thing = str(rig.link.description["id"])
    start = rig.node_clock.ms
    late = wrap(start + 2**30 - 5000)  # a frame taken just before the anchor moves past it
    before = rig.drivers.observed_ms(thing, late)
    far = wrap(start + 2**30 + 1)
    moved = rig.drivers.observed_ms(thing, far)  # past the threshold: the anchor moves here
    assert moved - before == 5001
    assert rig.drivers.observed_ms(thing, late) == before  # late frames still map back
    assert rig.drivers.observed_ms(thing, wrap(start + 2**31 + 2**30)) == before + 2**31 + 5000


def test_a_health_read_moves_the_anchor_for_a_link_with_no_samples(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    thing = str(rig.link.description["id"])
    for _ in range(30):
        rig.advance(DAY_MS)
        rig.drivers.health(thing)
    now = rig.drivers.observed_ms(thing, wrap(rig.node_clock.ms))
    assert abs(now - rig.wall.ms) <= 1000
