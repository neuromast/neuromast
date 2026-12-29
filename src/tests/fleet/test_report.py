"""Site reports distinguish what ran, what is still fresh and what the bench must verify."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Program, Site, cli, cycle, freshness, initialize, runtime
from neuromast.fleet.managed import Runtimes
from neuromast.fleet.models import Generation, Ollama
from neuromast.fleet.server import Surface
from neuromast.gateway.times import system_clock

from .test_pi import example
from .test_runtime import candidate, demo, setup


def test_count_only_recorded_losses_and_recoveries_across_restarts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setup(tmp_path)
    program = demo("program")
    program["steps"]["available"] = {
        "op": "read",
        "device": "edge",
        "channel": "memory_available_mib",
    }
    with (
        Fleet(tmp_path) as fleet,
        patch.object(runtime, "system_clock", return_value=system_clock()) as clock,
        patch.object(cycle, "system_clock", clock),
        patch.object(freshness, "elapsed_ms", return_value=0),
        patch.object(cycle, "host_read", side_effect=[23456, OSError(), OSError(), 23456]),
    ):
        with pytest.raises(ValueError, match="supply a revision"):
            fleet.report()
        revision = fleet.plan(Program.model_validate(program))["revision"]
        initial = fleet.report(revision)
        assert initial["activation"]["ok"] == 0
        assert initial["steps"]["available"]["work_ms"] == {}
        fleet.authorize(revision, approve=True)
        activated = fleet.deploy(revision)
        assert activated["outcome"] == "ok"
        for outcome in ("degraded", "degraded", "ok"):
            last_at = fleet.status()["last_at"]
            clock.return_value += 30_000
            assert fleet.scheduled(revision, last_at)["outcome"] == outcome
        with pytest.raises(ValueError, match="newer sample"):
            fleet.scheduled(revision, last_at)
        online = fleet.report()
        assert online["steps"]["available"]["current"] == "fresh"
        clock.return_value += 120_000
        expired = fleet.report()
        assert expired["steps"]["available"]["current"] == "unknown"
        assert expired["steps"]["available"]["unknown"] == 2
        fleet.stop()
    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", side_effect=AssertionError):
        original = fleet.history()
        report = fleet.report()
        assert report["source"] == "retained_site_events"
        assert report["physical_verification"] == "requires_separate_witness"
        assert report["approval"] == "approved"
        assert report["activation"]["ok"] == 1
        assert report["samples"]["ok"] == 1 and report["samples"]["degraded"] == 2
        assert report["scheduled_samples"] == 3 and report["sampling_stops"] == 1
        assert report["samples"]["elapsed_ms"]["n"] == 3
        live = report["steps"]["available"]
        assert live["fresh_reported"] == 2
        assert live["work_ms"]["n"] == 4 and live["work_ms"]["min"] >= 0
        assert live["unknown"] == 2 and live["losses"] == live["recoveries"] == 1
        assert report["steps"]["advice"]["fresh_simulated"] == 4
        output = json.dumps(report)
        for omitted in ("inspect_pot", '"value"', "memory_available_mib", str(tmp_path)):
            assert omitted not in output
        assert cli.main(["--home", str(tmp_path), "report", revision]) == 0
        assert json.loads(capsys.readouterr().out)["steps"] == report["steps"]
        with pytest.raises(ValueError, match="unknown revision"):
            fleet.report("sha256:" + "f" * 64)
        surface = Surface(tmp_path)
        result = surface.call("nm_fleet_history", {"report": revision})
        assert not result.is_error and result.structured_content
        assert result.structured_content["steps"] == report["steps"]
        mixed = {"report": revision, "after": fleet.status()["cursor"]}
        assert surface.call("nm_fleet_history", mixed).is_error
        assert fleet.history() == original


def test_approval_checks_and_inference_are_separate_from_device_verification(
    tmp_path: Path,
) -> None:
    initialize(tmp_path, Site.model_validate(example("model", "site")))
    with (
        Fleet(tmp_path) as fleet,
        patch.object(Ollama, "verify"),
        patch.object(Ollama, "generate") as generate,
        patch.object(runtime, "system_clock", return_value=system_clock()) as clock,
        patch.object(cycle, "system_clock", clock),
        patch.object(freshness, "elapsed_ms", return_value=0),
    ):
        revision = fleet.plan(Program.model_validate(example("model", "program")))["revision"]
        fleet.authorize(revision, approve=True)
        generate.return_value = Generation("wait", None)
        assert fleet.deploy(revision)["outcome"] == "failed"
        report = fleet.report(revision)
        assert report["activation"]["failed"] == 1 and report["model_checks"]["failed"] == 1
        assert report["steps"]["summary"]["fresh_simulated"] == 0
        clock.return_value += 10_000
        generate.side_effect = [
            Generation("inspect", 0),
            Generation("wait", 0),
            Generation("inspect", 0),
            Generation("inspect", 2048),
            Generation("inspect", None),
        ]
        assert fleet.deploy(revision)["outcome"] == "ok"
        for _ in range(2):
            clock.return_value += 10_000
            assert fleet.run(revision)["outcome"] == "ok"
        report = fleet.report()
        assert report["model_checks"] == {"passed": 2, "failed": 1}
        assert report["steps"]["summary"]["gpu_allocation"] == {
            "zero": 1,
            "positive": 1,
            "unreported": 1,
        }
        assert report["steps"]["summary"]["fresh_simulated"] == 3
        assert "inspect" not in json.dumps(report)
        fleet.authorize(revision, approve=False)
        assert fleet.report()["approval"] == "revoked"


def test_old_events_falling_out_of_history_never_count_as_current_evidence(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        for _ in range(257):
            fleet.stop()
        report = fleet.report(rev)
        assert report["window"]["truncated"]
        assert report["activation"]["ok"] == 0
        assert report["steps"]["raw"]["fresh_simulated"] == 0
        assert report["sampling_stops"] == 256


def test_candidate_that_ages_out_during_shutdown_never_goes_live(tmp_path: Path) -> None:
    setup(tmp_path)
    with (
        Fleet(tmp_path) as fleet,
        patch.object(runtime, "system_clock", return_value=system_clock()) as clock,
        patch.object(cycle, "system_clock", clock),
        patch.object(freshness, "elapsed_ms", return_value=0),
    ):
        rev = fleet.plan(candidate())["revision"]

        def slow_teardown(*args: Any) -> None:
            clock.return_value += 61_000

        with patch.object(Runtimes, "__exit__", side_effect=slow_teardown):
            result = fleet.deploy(rev)
        assert result["outcome"] == "failed"
        assert result["facts"]["raw"]["state"] == "unknown"
        assert fleet.status()["active"] is None
        assert fleet.report(rev)["activation"]["failed"] == 1
