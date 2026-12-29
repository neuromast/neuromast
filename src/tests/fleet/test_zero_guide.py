"""Run the Pi guide's included CLI commands on scripted host telemetry."""

import json
import shlex
from pathlib import Path

import pytest

from neuromast.cli import main
from neuromast.fleet import boards, cycle
from neuromast.fleet.schema import Obj

from .test_preflight_host import scripted_host_metadata

SRC = Path(__file__).resolve().parents[2]


def test_zero_commands_use_the_review_after_approval_and_leave_a_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(SRC)
    scripted_host_metadata(tmp_path, monkeypatch)
    monkeypatch.setattr(boards, "host_info", lambda: {"os": "Linux", "pi_zero_2w": True})
    monkeypatch.setattr(boards, "discover", lambda: {"candidates": list[str]()})
    metrics = {"memory_available_mib": 212, "uptime_s": 90, "cpu_temperature_c": 43}
    monkeypatch.setattr(cycle, "host_read", metrics.__getitem__)
    values = {"$HOME": str(tmp_path)}

    def commands(name: str) -> list[Obj]:
        lines = (SRC / "docs" / "_snippets" / f"zero_{name}.sh").read_text().splitlines()
        if name == "check":
            # The test is already installed. Execute every Neuromast invocation.
            assert lines.pop(0) == "uv sync --locked --no-dev"
        results: list[Obj] = []
        for line in lines:
            for key, value in values.items():
                line = line.replace(key, value)
            executable, *args = shlex.split(line)
            assert executable == ".venv/bin/neuromast"
            assert args[0] == "fleet"
            assert main(args) == 0
            result = capsys.readouterr()
            assert not result.err
            results.append(json.loads(result.out))
        return results

    *_, plan = commands("check")
    values["REVISION"] = plan["revision"]
    preflight, replay, proposed = commands("replay")
    assert preflight["next"] == "owner_review" and not proposed["approved"]
    assert replay["facts"]["memory"]["simulated"]
    approved, reviewed = commands("approve")
    assert approved["approved"] and reviewed["approved"]
    values["STATE_ID"] = reviewed["state_id"]
    deployed, status = commands("run")
    assert deployed["outcome"] == "ok" and deployed["operation"] == reviewed["state_id"]
    assert status["active"] == plan["revision"] and status["health"] == "healthy"
    assert status["last"]["facts"]["cpu"]["value"] == 43
    assert status["state_id"] != deployed["operation"]
