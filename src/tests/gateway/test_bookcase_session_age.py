"""EXD-2 on the bookcase: a serial read session held past 2^31 ms still dates samples now.
Simulated only."""

from contextlib import closing
from pathlib import Path

from neuromast.gateway.times import DAY_MS, parse_iso

from .test_bookcase import PLANT, Shelf


def test_a_bookcase_session_held_for_sixty_days_still_stamps_samples_now(tmp_path: Path) -> None:
    with closing(Shelf(tmp_path)) as shelf:
        link = shelf.core.drivers.links[shelf.plant_id]
        for _ in range(60):
            shelf.advance(DAY_MS)
            soil = shelf.soil()
            assert abs(parse_iso(str(soil["observed"])) - shelf.wall.ms) <= 1000
            assert soil["state"] == "fresh"
        assert shelf.core.drivers.links[shelf.plant_id] is link  # one session throughout


def test_fast_sensor_orders_reports_against_a_confirmed_read(tmp_path: Path) -> None:
    with closing(Shelf(tmp_path)) as shelf:
        device = shelf.plant
        device.clock.ms += 500
        device.pending += b"".join(device.node.report([device.ref]))
        start = shelf.wall.ms
        before = shelf.core.journal.head()
        shelf.advance(2000)
        samples = shelf.core.journal.entries(before, kinds=("fact",), key=f"{PLANT}/soil_raw")
        # All readings from this batch share one alignment. Preserve the gap
        # between the queued report and the read, including across later ticks.
        assert [parse_iso(row.body["observed"]) for row in samples] == [start, start + 2000]
        assert shelf.soil()["state"] == "fresh"
        device.pending += b"".join(device.node.report([device.ref]))
        shelf.advance(0)
        assert shelf.soil()["state"] == "fresh"
        assert parse_iso(shelf.soil()["observed"]) == shelf.wall.ms


def test_an_unsolicited_future_report_cannot_retime_a_read_session(tmp_path: Path) -> None:
    with closing(Shelf(tmp_path)) as shelf:
        device = shelf.plant
        original = shelf.core.drivers.links[shelf.plant_id].wall_at_hello
        device.clock.ms += 120000
        device.pending += b"".join(device.node.report([device.ref]))
        shelf.advance(0)  # no explicit read is due
        assert shelf.soil()["state"] == "stale"
        assert shelf.core.drivers.links[shelf.plant_id].wall_at_hello == original
