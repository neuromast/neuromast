"""EXD-2 on the bookcase: a serial read session held past 2^31 ms still dates samples now.
Simulated only."""

from contextlib import closing
from pathlib import Path

from neuromast.gateway.times import DAY_MS, parse_iso

from .test_bookcase import Shelf


def test_a_bookcase_session_held_for_sixty_days_still_stamps_samples_now(tmp_path: Path) -> None:
    with closing(Shelf(tmp_path)) as shelf:
        link = shelf.core.drivers.links[shelf.plant_id]
        for _ in range(60):
            shelf.advance(DAY_MS)
            soil = shelf.soil()
            assert abs(parse_iso(str(soil["observed"])) - shelf.wall.ms) <= 1000
            assert soil["state"] == "fresh"
        assert shelf.core.drivers.links[shelf.plant_id] is link  # one session throughout
