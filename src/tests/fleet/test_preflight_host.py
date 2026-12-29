"""Host preflight inspects only metadata for counters used by the proposed program."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Program, Site, boards, cycle, initialize, preflight
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Obj
from neuromast.fleet.server import Surface


def scripted_host_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give scripted Linux hosts their own procfs and thermal metadata, even on macOS."""
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "meminfo").touch()
    (proc / "uptime").touch()
    thermal = tmp_path / "thermal"
    zone = thermal / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("cpu-thermal\n")
    (zone / "temp").touch()
    monkeypatch.setattr(preflight, "PROC_ROOT", proc)
    monkeypatch.setattr(preflight, "THERMAL_ROOT", thermal)


def plan(*channels: str, host: str = "linux") -> Plan:
    site = Site.model_validate({"version": 1, "devices": {"edge": {"kind": host}}})
    steps: Obj = {
        f"input_{i}": {"op": "read", "device": "edge", "channel": channel}
        for i, channel in enumerate(channels)
    }
    program = Program.model_validate(
        {"version": 1, "name": "health", "interval_s": 30, "steps": steps}
    )
    return Plan.build(site, program)


@pytest.mark.parametrize("fault", ["absent", "battery", "bad_label", "no_temp", "unreadable"])
def test_agent_can_detect_a_missing_cpu_input_before_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    root = tmp_path / "thermal"
    monkeypatch.setattr(preflight, "THERMAL_ROOT", root)
    zone = root / "thermal_zone0"
    if fault != "absent":
        zone.mkdir(parents=True)
        label = {"battery": b"battery", "bad_label": b"\xff"}.get(fault, b"cpu-thermal")
        (zone / "type").write_bytes(label)
        if fault != "no_temp":
            (zone / "temp").write_text("41000")
    if fault == "unreadable":
        # Simulate denied access even if the test runner has elevated privileges.
        access = os.access

        def allowed(path: Path, mode: int) -> bool:
            return path != zone / "temp" and access(path, mode)

        monkeypatch.setattr(os, "access", allowed)

    proposal = plan("cpu_temperature_c")
    home = tmp_path / "site"
    initialize(home, proposal.site)
    with Fleet(home) as fleet:
        revision = fleet.plan(proposal.program)["revision"]
    response = Surface(home, "propose").call("nm_fleet_preflight", {"revision": revision})
    result = response.structured_content
    assert result and result["next"] == "resolve_checks"
    (check,) = result["checks"]
    assert check["dependency"] == "cpu_temperature_c" and not check["ok"]
    assert "CPU" in check["detail"] and "replan" in check["detail"]
    assert str(tmp_path) not in str(result)
    with Fleet(home) as fleet:
        assert fleet.review(revision)["approved"] is False and not fleet.status()["running"]


@pytest.mark.parametrize(
    ("host", "label"), [("pi_zero_2w", "cpu-thermal"), ("jetson", "CPU-therm")]
)
def test_detects_each_selected_counter_once_without_sampling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, label: str
) -> None:
    scripted_host_metadata(tmp_path, monkeypatch)
    root = tmp_path / "thermal"
    zone = root / "thermal_zone0"
    (zone / "type").write_text(label + "\n")
    monkeypatch.setattr(boards, "host_info", lambda: {host: True})
    proposal = plan("cpu_temperature_c", "memory_available_mib", "cpu_temperature_c", host=host)
    original = Path.read_text
    opened: list[Path] = []

    def read_label(path: Path, *, encoding: str | None = None) -> str:
        opened.append(path)
        return original(path, encoding=encoding)

    with (
        patch.object(cycle, "host_read", side_effect=AssertionError),
        patch.object(preflight, "_jetson", return_value="scripted"),
        patch.object(Path, "read_text", read_label),
    ):
        checks = preflight.preflight(proposal)
    assert opened == [zone / "type"]
    assert [c["dependency"] for c in checks] == [host, "cpu_temperature_c", "memory_available_mib"]
    assert all(c["ok"] for c in checks)


def test_preflight_uses_the_same_cpu_labels_and_fallback_as_the_sampler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preflight, "THERMAL_ROOT", tmp_path)
    for number, label in enumerate(("battery", "cpu-thermal", "CPU_THERM")):
        zone = tmp_path / f"thermal_zone{number}"
        zone.mkdir()
        (zone / "type").write_text(label)
        if number != 1:
            (zone / "temp").write_text("43600" if number == 2 else "18000")
    (check,) = preflight.preflight(plan("cpu_temperature_c"))
    assert check["ok"] and cycle.cpu_temperature(tmp_path) == 43.6


def test_missing_proc_files_block_the_affected_steps_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = tmp_path / "proc"
    monkeypatch.setattr(preflight, "PROC_ROOT", proc)
    proposal = plan("memory_available_mib", "uptime_s", "load_1m")
    with patch.object(os, "getloadavg", side_effect=AssertionError):
        memory, uptime, load = preflight.preflight(proposal)
        assert load["ok"] and not memory["ok"] and not uptime["ok"]
        assert "meminfo" in memory["detail"] and "uptime" in uptime["detail"]
        proc.mkdir()
        (proc / "uptime").touch()
        memory, uptime, load = preflight.preflight(proposal)
        assert not memory["ok"] and uptime["ok"] and load["ok"]
        assert preflight.preflight(plan("uptime_s")) == [uptime]
    with patch.object(os, "getloadavg", None):
        (load,) = preflight.preflight(plan("load_1m"))
        assert not load["ok"] and "getloadavg" in load["detail"]
