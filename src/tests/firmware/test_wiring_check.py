"""The read-only two-way pull wiring check, on scripted pins, and the host tool that prints it."""

import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from firmware.pico import wiring, wiring_check
from firmware.pico.wiring_check import CONNECTED_SPAN, OPEN_SPAN, SAMPLES, check, verdict
from tests.firmware.fakes import Machine

SRC = Path(__file__).resolve().parents[2]


def report(machine: Machine, pin: int = 28) -> list[str]:
    waits: list[int] = []
    lines = check(machine, waits.append, pin)
    assert waits == [wiring_check.SETTLE_MS] * 2
    return lines


def test_the_owners_soil_socket_reads_open_with_no_path_to_the_pin() -> None:
    """The probe in damp soil read 288 pulled down and 65,535 pulled up (real, 27 Nov)."""
    machine = Machine()
    soil = machine.ADC(28)
    soil.open = True
    lines = report(machine)
    assert lines == [
        "wiring check GP28 (read-only; nothing written to flash)",
        f"pull-down: median 288, range 288 to 288, {SAMPLES} samples",
        f"pull-up: median 65535, range 65535 to 65535, {SAMPLES} samples",
        "open, no path to the pin",
    ]


def test_a_driven_pin_reads_connected_with_its_count() -> None:
    machine = Machine()
    machine.ADC(26).raw = 320  # The pot, which the pulls do not move (real, 27 Nov).
    assert report(machine, 26)[-1] == "connected, about 320"


def test_it_drives_nothing_sets_each_pull_after_the_adc_and_leaves_no_pull() -> None:
    machine = Machine()
    machine.ADC(28).open = True
    machine.Pin.log.clear()
    report(machine)
    assert machine.Pin.log == [("pin", 28)] * 3  # The ADC exists first; then down, up, none.
    assert not machine.Pin.outputs and machine.Pin.pulls == {28: None}
    adc = machine.adcs[28]
    assert adc.conversions == 2 * (wiring_check.DISCARD + SAMPLES)


def test_the_median_ignores_a_stray_sample() -> None:
    machine = Machine()
    adc = machine.ADC(27)
    adc.raw = 4_000
    adc.queue = [0, 0, 65_535]  # Two discarded, then one stray inside the pull-down set.
    lines = report(machine, 27)
    assert lines[1].startswith("pull-down: median 4000, range 4000 to 65535")
    assert lines[-1] == "connected, about 4000"


@pytest.mark.parametrize(
    ("down", "up", "expected"),
    [
        (288, 65_535, "open, no path to the pin"),
        (65_535, 288, "open, no path to the pin"),
        (1_000, 1_000 + OPEN_SPAN, "open, no path to the pin"),
        (20_000, 20_000 + CONNECTED_SPAN, f"connected, about {20_000 + CONNECTED_SPAN // 2}"),
        (10_000, 30_000, "weak path, about 20000: the pulls move it by 20000 counts"),
    ],
)
def test_verdict_bands(down: int, up: int, expected: str) -> None:
    assert verdict(down, up) == expected


def test_only_the_three_adc_pins_are_checked() -> None:
    with pytest.raises(ValueError, match="GP26, GP27 or GP28"):
        check(Machine(), lambda _: None, 29)


def test_an_rp2350_refuses_the_pull_test(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image = "Raspberry Pi Pico 2 W with RP2350"
    monkeypatch.setattr(sys.implementation, "_machine", image, raising=False)
    wiring_check.main()
    assert capsys.readouterr().out.startswith("stop: RP2350-E9")


def test_the_host_tool_writes_the_pin_and_prints_run_then_a_separate_soft_reset(
    tmp_path: Path,
) -> None:
    output = tmp_path / "wiring dir"
    result = subprocess.run(
        [sys.executable, "-m", "firmware.pico.wiring", "27", str(output), "--port", "/dev/p q"],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=True,
    )
    script = output.resolve() / "wiring_check_gp27.py"
    assert [shlex.split(line) for line in result.stdout.splitlines()] == [
        ["mpremote", "connect", "/dev/p q", "run", str(script)],
        ["mpremote", "connect", "/dev/p q", "soft-reset"],
    ]
    text = script.read_text()
    assert "\nPIN = 27  #" in text and "\nPIN = 28  #" not in text
    assert text.replace("\nPIN = 27  #", "\nPIN = 28  #") == wiring.SOURCE.read_text()
    assert "+" not in result.stdout  # Never chained: see the module docstring.


@pytest.mark.parametrize(
    ("pin", "board", "message"),
    [(25, "pico", "GP26, GP27 or GP28"), (28, "pico2w", "RP2350-E9"), (28, "rp9", "unknown")],
)
def test_the_host_tool_refuses_other_pins_and_the_pico_2_w(
    pin: int, board: str, message: str, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match=message):
        wiring.write_check(tmp_path, pin, board)
    assert not list(tmp_path.iterdir())


def test_the_host_tool_reports_a_refusal_as_a_usage_error(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "firmware.pico.wiring", "29", str(tmp_path)],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2 and "GP26, GP27 or GP28" in result.stderr


def test_the_check_names_no_output_and_no_flash_write() -> None:
    source = wiring.SOURCE.read_text()
    for forbidden in ("Pin.OUT", "pins.OUT", "open(", ".value(", "I2C", "SPI", "PWM"):
        assert forbidden not in source, forbidden
