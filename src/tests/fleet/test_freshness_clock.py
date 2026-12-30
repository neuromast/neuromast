"""Elapsed time belongs to a reading, across graph steps, commit and later polls."""

import json
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Program, cycle, freshness, peers, runtime
from neuromast.fleet.managed import Runtimes
from neuromast.fleet.overview import render
from neuromast.gateway.times import parse_iso

from .test_runtime import candidate, demo, setup


def test_elapsed_uses_suspend_aware_clock_where_available(monkeypatch: pytest.MonkeyPatch) -> None:
    with patch.object(freshness.time, "clock_gettime_ns", return_value=5_123_456) as read:
        monkeypatch.setattr(freshness.time, "CLOCK_BOOTTIME", 77, raising=False)
        assert freshness.elapsed_ms() == 5
        read.assert_called_once_with(77)
        monkeypatch.delattr(freshness.time, "CLOCK_BOOTTIME")
        with patch.object(freshness.time, "monotonic_ns", return_value=2_345_678):
            assert freshness.elapsed_ms() == 2
        read.assert_called_once()


@dataclass
class Clock:
    wall: int = parse_iso("2026-01-01T00:00:00Z")
    tick: int = 10_000
    boot: str = "private-boot-a"

    def advance(self, elapsed: int, *, wall: int | None = None) -> None:
        self.tick += elapsed
        self.wall += elapsed if wall is None else wall


@pytest.fixture
def clock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Clock:
    setup(tmp_path)
    clock = Clock()
    for module in (cycle, runtime):
        monkeypatch.setattr(module, "system_clock", lambda: clock.wall)
    monkeypatch.setattr(freshness, "elapsed_ms", lambda: clock.tick)
    monkeypatch.setattr(freshness, "boot", lambda: clock.boot)
    return clock


@pytest.mark.parametrize(
    ("pause", "wall", "expected"),
    [(95, 95, "healthy"), (95, 0, "degraded"), (1000, 1000, "degraded")],
)
def test_delayed_clock_read_distinguishes_preemption_from_correction_or_expiry(
    tmp_path: Path, clock: Clock, pause: int, wall: int, expected: str
) -> None:
    program = Program.model_validate(demo("program") | {"max_age_s": 1})
    with Fleet(tmp_path) as fleet:
        assert fleet.deploy(fleet.plan(program)["revision"])["outcome"] == "ok"
        original = fleet.status()
        reads = 0

        def preempted() -> int:
            nonlocal reads
            now = clock.wall
            reads += 1
            if reads == 1:
                clock.advance(pause, wall=wall)
            return now

        with patch.object(runtime, "system_clock", preempted):
            status = fleet.status()
        assert status["health"] == fleet.status()["health"] == expected
        assert status["cursor"] == original["cursor"]
        if expected == "healthy":
            assert status["last"]["facts"]["raw"]["age_ms"] == pause
            assert fleet.status(original["view"])["unchanged"]
        else:
            assert status["issues"]["raw"] == "expired_or_clock_changed"


def test_elapsed_expiry_prevents_dependent_inference(tmp_path: Path, clock: Clock) -> None:
    program = Program.model_validate(demo("program") | {"max_age_s": 1})

    def sample(*args: object) -> int:
        # The second sample ends at the exact deadline for the first. The two
        # clocks can differ by a millisecond even without a jump.
        clock.advance(500, wall=499)
        return 21

    with (
        Fleet(tmp_path) as fleet,
        patch.object(cycle.Cycle, "_read", side_effect=sample),
        patch.object(cycle, "classify") as classify,
    ):
        rev = fleet.plan(program)["revision"]
        result = fleet.deploy(rev)
        assert result["outcome"] == "failed"
        assert result["facts"]["raw"]["state"] == "unknown"
        assert result["facts"]["warmth"]["state"] == "fresh"
        assert result["facts"]["advice"]["reason"] == "input_unavailable"
        classify.assert_not_called()


@pytest.mark.parametrize(("duration", "lag"), [(950, 1), (950, 900), (2000, 1900)])
def test_elapsed_floor_survives_teardown_and_commit(
    tmp_path: Path, clock: Clock, duration: int, lag: int
) -> None:
    def teardown(*args: object) -> None:
        clock.advance(duration, wall=duration - lag)

    with Fleet(tmp_path) as fleet:
        first = fleet.plan(candidate())["revision"]
        assert fleet.deploy(first)["outcome"] == "ok"
        plan = fleet.plan(Program.model_validate(demo("program") | {"max_age_s": 1}))
        with patch.object(Runtimes, "__exit__", side_effect=teardown):
            result = fleet.deploy(plan["revision"], if_state=plan["state_id"])
        if lag > 1:
            # Too little wall time passed to trust the timestamps, even before expiry.
            assert result["outcome"] == "failed"
            assert fleet.receipt(plan["state_id"])["outcome"] == "failed"
            assert result["facts"]["advice"]["value"] is None
            assert fleet.status()["active"] == first
            return
        assert result["outcome"] == "ok"
        assert fleet.status()["health"] == "healthy"
    with Fleet(tmp_path) as fleet:
        # The one millisecond difference must not buy another millisecond of life.
        clock.advance(50)
        assert fleet.status()["last"]["facts"]["raw"]["state"] == "unknown"


def test_corrected_wall_clock_cannot_give_a_peer_a_longer_window(
    tmp_path: Path, clock: Clock
) -> None:
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(demo("program") | {"max_age_s": 120}))["revision"]
        deployed = fleet.deploy(rev)
        initial = fleet.status()
        clock.advance(110_000, wall=1000)
        current = fleet.status(initial["view"])
        shared = peers.export(current, rev, ["raw"])
        assert current["cursor"] == initial["cursor"]
        for fact in (shared["facts"]["raw"], current["last"]["facts"]["raw"]):
            assert fact["state"] == "unknown" and fact["value"] is None
        assert current["last"]["facts"]["raw"]["last_valid"]["age_ms"] is None
        for public in (deployed, current, shared, fleet.history(), fleet.report()):
            assert clock.boot not in str(public) and '"_time"' not in json.dumps(public)

    with Fleet(tmp_path) as fleet:
        clock.advance(0, wall=109_000)
        assert fleet.status()["health"] == "degraded"
        assert fleet.history(1)[0]["result"]["facts"]["raw"]["state"] == "fresh"
        assert fleet.run(rev)["outcome"] == "ok"
        assert fleet.status()["health"] == "healthy"


@pytest.mark.parametrize("poll_before_sampling", [True, False])
def test_new_boot_cannot_date_an_unrecovered_step(
    tmp_path: Path, clock: Clock, poll_before_sampling: bool
) -> None:
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        assert fleet.deploy(rev)["outcome"] == "ok"
    clock.boot = "private-boot-b"
    clock.advance(100)
    with Fleet(tmp_path) as fleet:
        if poll_before_sampling:
            raw = fleet.status()["last"]["facts"]["raw"]
            assert raw["last_valid"]["age_ms"] is None
        with patch.object(cycle.Cycle, "_read", side_effect=[None, 25]):
            assert fleet.run(rev)["outcome"] == "degraded"
        clock.advance(100)
        with patch.object(cycle.Cycle, "_read", return_value=None):
            assert fleet.run(rev)["outcome"] == "degraded"
        facts = fleet.status()["last"]["facts"]
        assert facts["raw"]["last_valid"]["value"] == 27800
        assert facts["raw"]["last_valid"]["age_ms"] is None
        assert facts["advice"]["last_valid"]["age_ms"] is None
        assert facts["warmth"]["last_valid"]["age_ms"] == 100
        assert fleet.run(rev)["outcome"] == "ok"
        clock.advance(100)
        with patch.object(cycle.Cycle, "_read", return_value=None):
            fleet.run(rev)
        assert fleet.status()["last"]["facts"]["raw"]["last_valid"]["age_ms"] == 100


def test_conditional_poll_notices_lost_ages_when_all_inputs_were_already_unknown(
    tmp_path: Path, clock: Clock
) -> None:
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        clock.advance(100)
        with patch.object(cycle.Cycle, "_read", return_value=None):
            fleet.run(rev)
        before = fleet.status()
        assert before["last"]["facts"]["raw"]["last_valid"]["age_ms"] == 100
        clock.boot = "private-boot-b"
        after = fleet.status(before["view"])
        assert after["cursor"] == before["cursor"]
        assert after["last"]["facts"]["raw"]["last_valid"]["age_ms"] is None
        assert fleet.status(after["view"])["unchanged"]


def test_expired_sample_waits_for_watcher_but_failed_sensor_needs_diagnosis(
    tmp_path: Path, clock: Clock
) -> None:
    with Fleet(tmp_path) as site:
        rev = site.plan(candidate())["revision"]
        site.deploy(rev)
        clock.advance(60_000)
        with site.supervisor():
            status = site.status()
            assert status["health"] == "degraded" and status["next_sample_at"]
            assert status["next"] == "wait_for_next_sample"
            assert site.review(rev)["next"] == site.preflight(rev)["next"] == status["next"]
            assert "Wait for the next scheduled sample" in render(status)
        assert site.status(status["view"])["next"] == "run_once_or_start_watcher"
        with patch.object(cycle.Cycle, "_read", return_value=None):
            assert site.run(rev)["outcome"] == "degraded"
        assert site.status()["next"] == "inspect_missing_inputs"
        assert site.review(rev)["next"] == "inspect_missing_inputs"
        site.stop()
        assert site.status()["next"] == "review_before_restart"
        assert site.review(rev)["next"] == "deploy"
