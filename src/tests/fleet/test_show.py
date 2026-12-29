"""Exercise operator guidance with two independent, simulated installations."""

from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.cli import main
from neuromast.fleet import Fleet, cycle
from neuromast.fleet.overview import render

from .test_runtime import candidate, setup


def test_show_keeps_followup_commands_on_the_selected_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    default = tmp_path / ".neuromast" / "fleet"
    selected = tmp_path / "private station"
    setup(default)
    setup(selected)

    def show() -> str:
        assert main(["fleet", "--home", str(selected), "show"]) == 0
        text = capsys.readouterr().out
        assert str(selected) not in text
        assert "Replace SITE with this site's directory." in text
        return text

    with Fleet(default) as other, Fleet(selected) as site:
        other.deploy(other.plan(candidate())["revision"])
        plan = site.plan(candidate())
        assert "neuromast fleet --home SITE history" in show()
        site.deploy(plan["revision"])
        manual = show()
        assert "neuromast fleet --home SITE run REVISION --if-state STATE" in manual
        assert "neuromast fleet --home SITE watch" in manual
        with site.supervisor():
            command = show().splitlines()[-1].split()
            assert command == ["neuromast", "fleet", "--home", "SITE", "stop"]
            command[3] = str(selected)
            assert main(command[1:]) == 0
            capsys.readouterr()
            assert not site.status()["running"] and other.status()["running"]
            assert "neuromast fleet --home SITE review REVISION" in show()


def test_show_traces_readings_through_public_device_and_step_names(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as site:
        revision = site.plan(candidate())["revision"]
        site.deploy(revision)
        status = site.status()
        status["last"]["facts"]["raw"]["producer"] = "urn:nm:thing:private/soil"
        shown = render(status)
        assert "measured simulated via pot" in shown and "private" not in shown
        assert "measured simulated via room" in shown
        assert "computed simulated from raw" in shown
        assert "inferred simulated via edge from dry_index, warmth" in shown
        with patch.object(cycle.Cycle, "_read", side_effect=[None, 26]):
            assert site.run(revision)["outcome"] == "degraded"
        degraded = render(site.status())
        assert "missing_reading" in degraded and "via pot" in degraded
        assert "input_unavailable" in degraded and "from dry_index, warmth" in degraded
        assert "inspect_pot" not in degraded
        assert "neuromast fleet --home SITE status" in degraded
        assert "neuromast fleet --home SITE preflight REVISION" in degraded
