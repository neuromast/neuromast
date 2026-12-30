"""Digital input admission and Linux GPIO transactions with scripted line metadata."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from neuromast.fleet import Fleet, Program, Site, boards, gpio, initialize
from neuromast.fleet.cli import main
from neuromast.fleet.schema import Replay

from .test_pi import example


def api() -> MagicMock:
    driver = MagicMock()
    driver.line.Direction.INPUT = SimpleNamespace(name="INPUT")
    driver.line.Bias.AS_IS = "unchanged"
    driver.line.Value.ACTIVE = "on"
    driver.line.Value.INACTIVE = "off"
    chip = driver.Chip.return_value.__enter__.return_value
    chip.get_info.return_value = SimpleNamespace(label="pinctrl-bcm2835", num_lines=28)
    chip.get_line_info.return_value = SimpleNamespace(
        name="GPIO17", direction=driver.line.Direction.INPUT, used=False
    )
    request = chip.request_lines.return_value.__enter__.return_value
    request.get_values.return_value = ["on"]
    return driver


@pytest.mark.parametrize("error", [None, ImportError(), OSError()])
def test_old_or_unloadable_gpio_driver_blocks_before_open(
    error: Exception | None, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = SimpleNamespace(Chip=MagicMock())
    with patch.object(gpio, "import_module", return_value=legacy, side_effect=error):
        assert not gpio.available()
        assert main(["gpio-info", "--chip", "/dev/gpiochip0"]) == 1
        assert "gpiod v2" in capsys.readouterr().err
    legacy.Chip.assert_not_called()


def test_gpio_info_does_not_claim_lines(capsys: pytest.CaptureFixture[str]) -> None:
    driver = api()
    with patch.object(gpio, "import_module", return_value=driver):
        assert gpio.available()
        driver.Chip.assert_not_called()
        assert main(["gpio-info", "--chip", "/dev/gpiochip0"]) == 0
        info = capsys.readouterr().out
        assert "GPIO17" in info and "pinctrl-bcm2835" in info
        assert main(["gpio-info", "--chip", "/dev/ttyACM0"]) == 1
    driver.Chip.assert_called_once_with("/dev/gpiochip0")
    driver.Chip.return_value.__enter__.return_value.request_lines.assert_not_called()


def test_only_requested_inputs_are_claimed_once(tmp_path: Path) -> None:
    site = example("pi-contact", "site")
    site["devices"]["header"]["channels"]["other"] = {"offset": 22, "line_name": "GPIO22"}
    initialize(tmp_path, Site.model_validate(site))
    program = example("pi-contact", "program")
    program["steps"]["again"] = program["steps"]["closed"]
    driver = api()
    chip = driver.Chip.return_value.__enter__.return_value
    with (
        patch.object(boards, "host_info", return_value={"pi_zero_2w": True}),
        patch.object(gpio, "_api", return_value=driver),
        Fleet(tmp_path) as fleet,
    ):
        rev = fleet.plan(Program.model_validate(program))["revision"]
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        driver.Chip.assert_not_called()
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert result["outcome"] == "ok" and result["facts"]["closed"]["value"] is True
        assert result["facts"]["again"]["value"] is True
        chip.get_line_info.assert_called_once_with(17)
        driver.LineSettings.assert_called_once_with(
            direction=driver.line.Direction.INPUT, bias=driver.line.Bias.AS_IS, active_low=True
        )
        chip.request_lines.assert_called_once_with(
            config={17: driver.LineSettings.return_value}, consumer="neuromast"
        )
        chip.request_lines.return_value.__exit__.assert_called_once()
        assert fleet.status()["running"]


@pytest.mark.parametrize("issue", ["host", "chip", "offset", "name", "used", "output"])
def test_gpio_binding_must_match_before_a_claim(issue: str, tmp_path: Path) -> None:
    driver = api()
    chip = driver.Chip.return_value.__enter__.return_value
    if issue == "chip":
        chip.get_info.return_value.label = "other"
    elif issue == "offset":
        chip.get_info.return_value.num_lines = 4
    elif issue == "name":
        chip.get_line_info.return_value.name = "some_other_line"
    elif issue == "used":
        chip.get_line_info.return_value.used = True
    elif issue == "output":
        chip.get_line_info.return_value.direction = "OUTPUT"
    initialize(tmp_path, Site.model_validate(example("pi-contact", "site")))
    with (
        patch.object(boards, "host_info", return_value={"pi_zero_2w": issue != "host"}),
        patch.object(gpio, "_api", return_value=driver),
        Fleet(tmp_path) as fleet,
    ):
        rev = fleet.plan(Program.model_validate(example("pi-contact", "program")))["revision"]
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["outcome"] == "failed"
        assert not fleet.status()["running"]
        chip.request_lines.assert_not_called()


def test_gpio_uses_boolean_levels_in_graph_and_replay(tmp_path: Path) -> None:
    initialize(tmp_path, Site.model_validate(example("pi-contact", "site")))
    program = example("pi-contact", "program")
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(program))["revision"]
        good = Replay(revision=rev, readings=example("pi-contact", "readings"))
        assert fleet.replay(good)["facts"]["closed"]["value"] is True
        bad = Replay(revision=rev, readings={"closed": 1})
        assert fleet.replay(bad)["facts"]["closed"]["state"] == "unknown"
        program["steps"]["bad"] = {"op": "scale", "source": "closed", "factor": 2, "unit": "V"}
        with pytest.raises(ValueError, match="numeric"):
            fleet.plan(Program.model_validate(program))


def test_invalid_gpio_inventory() -> None:
    raw = example("pi-contact", "site")
    channel = raw["devices"]["header"]["channels"]["contact"]
    raw["devices"]["header"]["channels"]["duplicate"] = channel.copy()
    with pytest.raises(ValueError, match="offset"):
        Site.model_validate(raw)
    del raw["devices"]["header"]["channels"]["duplicate"]
    raw["devices"]["header"]["host"] = "unknown"
    with pytest.raises(ValueError, match="Linux host"):
        Site.model_validate(raw)
