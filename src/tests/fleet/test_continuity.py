"""A reboot, interrupted sample or transient grant loss must not become a fresh result."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from neuromast.fleet import (
    Fleet,
    Program,
    Site,
    boards,
    cli,
    cycle,
    freshness,
    initialize,
    peers,
    runtime,
)
from neuromast.fleet.schema import decode
from neuromast.gateway.times import parse_iso

from .test_edge import PIN, Backend, model_plan
from .test_pi import example


@pytest.fixture
def station(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Mock, Mock]:
    """Use the Zero's example with a ten-second cooldown and two-minute freshness window."""
    initialize(tmp_path, Site.model_validate(example("pi-zero", "site")))
    clock = Mock(return_value=parse_iso("2026-01-15T12:00:00Z"))
    for module in (runtime, cycle, cli):
        monkeypatch.setattr(module, "system_clock", clock)
    monkeypatch.setattr(freshness, "elapsed_ms", lambda: 0)
    monkeypatch.setattr(boards, "host_info", lambda: {"pi_zero_2w": True})
    read = Mock(return_value=32)
    monkeypatch.setattr(cycle, "host_read", read)
    with Fleet(tmp_path) as fleet:
        revision = fleet.plan(Program.model_validate(example("pi-zero", "program")))["revision"]
        fleet.authorize(revision, approve=True)
        assert fleet.deploy(revision)["outcome"] == "ok"
    read.reset_mock()
    return revision, clock, read


def test_correcting_the_clock_cannot_revive_an_expired_pi_reading(
    tmp_path: Path, station: tuple[str, Mock, Mock]
) -> None:
    revision, clock, read = station
    start = clock.return_value
    with Fleet(tmp_path) as fleet:
        original = fleet.status()
        clock.return_value = start + 125_000
        expired = fleet.status(original["view"])
        assert expired["last"]["facts"]["cpu"]["state"] == "unknown"

    # The Pi starts behind its last sample and catches up before a new sample is due.
    with Fleet(tmp_path) as rebooted:
        clock.return_value = start - 2_000
        assert not rebooted.status()["clock_ready"]
    clock.return_value = start + 1_000
    with Fleet(tmp_path) as fleet, fleet.supervisor():
        current = fleet.status()
        assert current["last_at"] == original["last_at"]
        shared = peers.export(current, revision, ["cpu"])
        for fact in (current["last"]["facts"]["cpu"], shared["facts"]["cpu"]):
            assert fact["state"] == "unknown" and fact["value"] is None
        read.assert_not_called()
        clock.return_value = start + 126_000
        read.return_value = 34
        assert fleet.run(revision)["outcome"] == "ok"
        assert fleet.status()["last"]["facts"]["cpu"]["value"] == 34


@pytest.mark.parametrize("change", ["boot", "elapsed"])
def test_wall_clock_alone_cannot_prove_freshness_after_a_restart(
    tmp_path: Path, station: tuple[str, Mock, Mock], change: str
) -> None:
    revision, clock, read = station
    clock.return_value += 10_000
    with (
        patch.object(freshness, "boot", return_value="private-boot-a") as boot,
        patch.object(freshness, "elapsed_ms", return_value=12_000) as elapsed,
    ):
        with Fleet(tmp_path) as fleet:
            event = fleet.run(revision)
            original = fleet.status()
            assert original["health"] == "healthy"
        read.reset_mock()
        clock.return_value += 1_000
        if change == "boot":
            boot.return_value = "private-boot-b"
        else:
            elapsed.return_value += 121_000
        with Fleet(tmp_path) as fleet:
            status = fleet.status(original["view"])
            assert status["cursor"] == original["cursor"]
            cpu = status["last"]["facts"]["cpu"]
            assert cpu["state"] == "unknown" and cpu["value"] is None
            assert cpu["last_valid"]["age_ms"] is None
            history = fleet.history(1)
            assert history[0]["result"]["facts"]["cpu"]["state"] == "fresh"
            for public in (original, event, status, history, fleet.report()):
                assert "private-boot-" not in str(public)
            read.assert_not_called()


@pytest.mark.parametrize("scheduled", [True, False], ids=["watcher", "manual_without_token"])
def test_interrupted_sample_waits_for_inspection_and_a_full_cooldown(
    tmp_path: Path, station: tuple[str, Mock, Mock], scheduled: bool
) -> None:
    revision, clock, read = station
    clock.return_value += 60_000

    def slow_read(channel: str) -> int:
        if channel == "cpu_temperature_c":
            clock.return_value += 11_000
        if channel == "uptime_s":
            raise KeyboardInterrupt
        return 33

    read.side_effect = slow_read
    with Fleet(tmp_path) as fleet, fleet.supervisor():
        before = fleet.status()
        with pytest.raises(KeyboardInterrupt):
            if scheduled:
                fleet.scheduled(revision, before["last_at"])
            else:
                fleet.run(revision)

    # The start of the cycle is already outside the cooldown. The last device call is not.
    clock.return_value += 200
    read.side_effect = None
    read.reset_mock()
    with Fleet(tmp_path) as fleet, fleet.supervisor():
        status = fleet.status()
        assert status["health"] == "unconfirmed" and status["next_sample_at"] is None
        assert status["last"]["facts"]["cpu"]["value"] is None
        pending = status["unconfirmed"]
        assert pending["revision"] == revision and pending["action"] == "run"
        operation = pending["operation"]
        assert fleet.receipt(operation)["outcome"] == "unknown"
        with pytest.raises(PermissionError, match="inspection"):
            fleet.run(revision)
        clock.return_value += 60_000
        with (
            patch.object(cli.time, "sleep", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            cli.watch(fleet)
        read.assert_not_called()
        fleet.acknowledge(operation)
        assert not fleet.status()["running"]
        assert fleet.receipt(operation)["outcome"] == "unknown"

    with Fleet(tmp_path) as fleet:
        fleet.authorize(revision, approve=True)
        state = fleet.review(revision)["state_id"]
        with pytest.raises(ValueError, match="cooldown"):
            fleet.deploy(revision, if_state=state)
        read.assert_not_called()
        clock.return_value += 10_000
        assert fleet.deploy(revision, if_state=state)["outcome"] == "ok"
        assert fleet.status()["health"] == "healthy"


def test_completed_watch_cycle_preserves_a_reviewed_switch(
    tmp_path: Path, station: tuple[str, Mock, Mock]
) -> None:
    revision, clock, _ = station
    with Fleet(tmp_path) as fleet, fleet.supervisor():
        candidate = Program.model_validate(example("pi-zero", "program") | {"name": "revised"})
        change = fleet.plan(candidate)["revision"]
        fleet.authorize(change, approve=True)
        review = fleet.review(change)
        clock.return_value += 60_000
        assert fleet.scheduled(revision, fleet.status()["last_at"])["outcome"] == "ok"
    with Fleet(tmp_path) as fleet:
        status = fleet.status()
        assert "unconfirmed" not in status and status["state_id"] == review["state_id"]
        clock.return_value += 10_000
        assert fleet.deploy(change, if_state=review["state_id"], agent=True)["outcome"] == "ok"


def test_transient_grant_loss_during_optional_gpu_lookup_cancels_activation(
    tmp_path: Path,
) -> None:
    backend = Backend()
    backend.port, backend.tag = 11434, PIN
    program = model_plan(tmp_path, backend)
    dropped = False

    def available() -> bool:
        nonlocal dropped
        paths = [path for path, _ in backend.calls]
        # The next request after verifying the generated answer would be /api/ps.
        if not dropped and "/api/generate" in paths and paths[-1] == "/api/show":
            dropped = True
            return False
        return True

    with Fleet(tmp_path, available=available) as fleet, patch("http.client.HTTPConnection") as http:
        connection = http.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status, response.length = 200, 0

        def reply(limit: int) -> bytes:
            request = connection.request.call_args
            path, body = request.args[1], request.kwargs["body"]
            return json.dumps(backend.answer(path, decode(body) if body else {})).encode()[:limit]

        response.read.side_effect = reply
        review = fleet.plan(program)
        fleet.authorize(review["revision"], approve=True)
        result = fleet.deploy(review["revision"], if_state=review["state_id"])
        assert dropped and result["outcome"] == "cancelled"
        assert "facts" not in result
    with Fleet(tmp_path) as fleet:
        assert fleet.status()["active"] is None
        assert fleet.receipt(review["state_id"])["outcome"] == "cancelled"
        assert backend.generated not in str(fleet.history())
