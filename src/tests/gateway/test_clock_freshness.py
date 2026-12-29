"""A time correction cannot grant more life to a measurement or its dependants."""

from pathlib import Path
from typing import Any

from neuromast.gateway.records import errors
from neuromast.gateway.times import parse_iso

from .rig import AGENT, SOIL, Rig
from .test_onboarding_reads import THING, add_camera, capture
from .test_state import basil


def test_an_expired_gateway_observation_cannot_become_current_by_rewinding_time(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    basil(rig)
    rig.gateway.calibrate(AGENT, SOIL, [(28000, 0.0), (18000, 1.0)])
    before = rig.journal.head()
    rig.gateway.tick()
    original = rig.gateway.state.latest(SOIL)
    assert original is not None and original["state"] == "fresh"
    assert "valid_until" in original
    start = rig.wall.ms
    committed = rig.journal.head()
    rig.wall.ms = parse_iso(original["valid_until"])
    stale_soil = rig.gateway.state.latest(SOIL)
    assert stale_soil is not None and stale_soil["state"] == "stale"
    rig.wall.ms = start + 1_000
    for args in ({"mode": "snapshot"}, {"mode": "changes", "cursor": f"j{before}"}):
        view: Any = rig.gateway.observe(AGENT, args)
        assert errors(view, "tools/nm_observe.result.json") == []
        stale = {x["fact"] for x in view["facts"] if x["state"] == "stale"}
        assert {"soil_raw", "moisture_index"} <= stale
    assert rig.journal.head() == committed
    assert (
        rig.gateway.state.history("basil/soil_raw", start - 2000, start, 10)[-1]["state"] == "fresh"
    )
    # Reading did not invent a journal entry. A new sample with a new sequence can recover.
    assert not rig.gateway.state.changes(committed, committed)
    rig.advance(2000)
    rig.gateway.tick()
    updated = rig.gateway.state.latest(SOIL)
    assert updated is not None and updated["state"] == "fresh"
    assert updated["journal_rev"] > committed


def test_clock_before_observation_makes_the_current_value_stale(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    start = rig.wall.ms
    rig.wall.ms -= 1000
    for now in (rig.wall.ms, start, start + 1):
        rig.wall.ms = now
        fact = rig.gateway.state.latest(SOIL)
        assert fact is not None and fact["state"] == "stale"
        assert errors(fact, "fact.schema.json") == []


def test_lost_camera_clock_regression_does_not_invent_zero_age(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, camera = add_camera(rig)
    rig.gateway.tick()
    rig.advance(1000)
    camera.online = False
    assert rig.drivers.health(THING) is None
    assert capture(rig)["last_valid"]["age_ms"] == 1000
    rig.wall.ms -= 2000
    historical = capture(rig)
    assert historical["state"] == "unknown" and historical["value"] is None
    assert "age_ms" not in historical["last_valid"]
    assert historical["last_valid"]["observed"]


def test_slow_hello_does_not_date_every_new_reading_in_the_future(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    started = rig.wall.ms
    rig.advance(75)  # hello response in flight, the node clock is also advancing
    link = rig.drivers.attach(rig.link.description, rig.session, simulated=True, hello_at=started)
    assert link.wall_at_hello == started
    assert link.fresh_after_ms == started + 75  # still exclude samples from before the reply
    rig.advance(500)
    rig.gateway.tick()
    measured = rig.gateway.state.latest(SOIL)
    assert measured is not None and measured["state"] == "fresh"
    assert parse_iso(measured["observed"]) == parse_iso(measured["produced"]) == started + 575


def test_fast_sensor_correction_preserves_delayed_age_and_lease_time(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    thing = str(rig.link.description["id"])
    tick = rig.session.tick
    deadline = rig.drivers.observed_ms(thing, tick + 9000)
    # An unsolicited report cannot alter the anchor. A solicited read can
    # correct a device clock running ahead, keeping frame times relative.
    assert rig.drivers.sample_ms(thing, tick + 400) > rig.wall.ms
    assert rig.drivers.sample_ms(thing, tick + 400, solicited=True) == rig.wall.ms
    assert rig.drivers.sample_ms(thing, tick - 600) == rig.wall.ms - 1000
    assert rig.drivers.observed_ms(thing, tick + 9000) == deadline
    # Receiving now an older sample must never move its timestamp forward.
    rig.wall.ms += 9000
    assert rig.drivers.sample_ms(thing, tick + 400, solicited=True) == rig.wall.ms - 9000


def test_backward_host_step_retires_the_old_value_until_a_new_read(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    original = rig.gateway.state.latest(SOIL)
    assert original is not None and original["state"] == "fresh"
    rig.wall.ms -= 60000
    cached = rig.gateway.state.latest(SOIL)
    assert cached is not None and cached["state"] == "stale"
    rig.advance(2000)
    rig.gateway.tick()
    measured = rig.gateway.state.latest(SOIL)
    assert measured is not None and measured["state"] == "fresh"
    assert measured["journal_rev"] > original["journal_rev"]
    assert "inputs" in measured and "inputs" in original
    assert measured["inputs"] != original["inputs"]
    assert parse_iso(measured["observed"]) == rig.wall.ms


def test_fast_frame_cannot_borrow_a_newer_read_or_get_an_evidence_handle(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, camera = add_camera(rig)
    camera.frame_tick = 500
    rig.gateway.tick()
    frame = capture(rig)
    assert frame["state"] == "stale"
    assert "handle" not in frame["value"]
    assert not rig.gateway.evidence_store.samples
    rig.advance(1000)
    assert capture(rig)["state"] == "stale"
