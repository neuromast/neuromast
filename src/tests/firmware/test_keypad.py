"""Exercise the scripted keypad's signed device limits and safe output path."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from firmware.pico.boards import STOP_SENSE_PIN
from firmware.pico.deploy import manifest_for
from firmware.pico.keypad import KEYPAD_BUTTONS, KEYPAD_ENABLE_PIN, KEYPAD_STOP, KeypadStatus
from firmware.pico.limits import KEYPAD_MAX_ON_MS, KEYPAD_MIN_GAP_MS, LAMP_WINDOW_MS
from firmware.pico.main import FileStorage
from neuromast.sim.port import Clock, Store
from tests.firmware.fakes import KeypadMachine, PicoPort
from tests.firmware.test_showcase import press
from tests.schemas import errors
from tests.support import Gateway


@pytest.fixture
def keypad(tmp_path: Path) -> tuple[Gateway, KeypadMachine]:
    clock = Clock()
    machine = KeypadMachine(clock)

    def wait(ms: int) -> None:
        clock.ms += ms

    board = KeypadStatus(machine, clock, wait)
    machine.Pin[STOP_SENSE_PIN].value(1)
    storage = cast(Store, FileStorage(str(tmp_path / "state.json"), acting=True))
    manifest = manifest_for("keypad-status-board")
    assert not errors(json.loads(manifest), "manifest.schema.json")
    port = PicoPort(clock, storage, bytes, board=board, manifest=manifest, acting=True)
    gateway = Gateway(port, at=65_000)
    gateway.pair()
    gateway.hello()
    assert gateway.call("health", {})["latched"] == ["actuation"]
    assert not machine.Pin[KEYPAD_ENABLE_PIN]() and not machine.lights.frames
    press(gateway, machine)  # Reset the boot latch.
    return gateway, machine


def test_keypad_signed_show_caps_duration_brightness_and_minute_budget(
    keypad: tuple[Gateway, KeypadMachine],
) -> None:
    gateway, machine = keypad
    lamp = machine.Pin[KEYPAD_ENABLE_PIN]
    (timer,) = machine.Timer.created
    args = {"msg": "ready", "for_ms": KEYPAD_MAX_ON_MS}

    press(gateway, machine)
    too_long = gateway.write("pads", args | {"for_ms": KEYPAD_MAX_ON_MS + 1}, "over-length")
    assert (too_long["reason"], too_long["field"], too_long["bound"]) == (
        "out_of_range",
        "for_ms",
        KEYPAD_MAX_ON_MS,
    )
    arbitrary = gateway.write("pads", args | {"msg": "arbitrary"}, "unlisted-pattern")
    assert (arbitrary["reason"], arbitrary["field"]) == ("out_of_range", "msg")
    assert not lamp() and not machine.lights.frames

    for run in range(2):
        press(gateway, machine)
        result = gateway.write("pads", args, f"inside-budget-{run}", ttl_ms=LAMP_WINDOW_MS)
        assert result["state"] == "running" and machine.lights.lit == {0, 1}
        frame = machine.lights.frames[-1]
        assert frame == (
            b"\x00" * 4 + b"\xe2\x00\x18\x00" * 2 + b"\xe0\x00\x00\x00" * 14 + b"\x00" * 4
        )
        gateway.port.clock.ms = timer.deadline_ms
        timer.fire()
        assert not lamp() and not machine.lights.lit
        gateway.poll()
        if run == 0:
            early = gateway.write("pads", args, "no-discharge-gap", ttl_ms=LAMP_WINDOW_MS)
            assert (early["reason"], early["field"]) == ("interlock", "owner_enable")
            # A fresh GPIO gesture takes part of the discharge gap.
            press(gateway, machine)
            early = gateway.write("pads", args, "inside-discharge-gap", ttl_ms=LAMP_WINDOW_MS)
            assert (early["reason"], early["field"]) == ("interlock", "pads_ready")
        gateway.port.clock.ms += KEYPAD_MIN_GAP_MS

    press(gateway, machine)
    over = gateway.write("pads", args, "over-budget", ttl_ms=LAMP_WINDOW_MS)
    assert (over["reason"], over["field"], over["bound"]) == ("over_budget", "on_ms_per_min", 0)
    assert not lamp() and len(machine.lights.frames) == 2


def _press_stop(machine: KeypadMachine) -> None:
    machine.keys.pressed |= 1 << KEYPAD_STOP


def _lose_inputs(machine: KeypadMachine) -> None:
    machine.keys.fault = True


@pytest.mark.parametrize("trigger", [_press_stop, _lose_inputs], ids=["pad-stop", "input-fault"])
def test_keypad_stop_or_input_fault_cuts_and_latches_without_serial(
    keypad: tuple[Gateway, KeypadMachine], trigger: Callable[[KeypadMachine], None]
) -> None:
    gateway, machine = keypad
    press(gateway, machine)
    start = gateway.write("pads", {"msg": "check", "for_ms": 400}, "started")
    assert start["state"] == "running" and machine.lights.lit == {4, 5}

    trigger(machine)
    gateway.poll()
    assert not machine.lights.lit and not machine.Pin[KEYPAD_ENABLE_PIN]()
    result = gateway.call("read", {"refs": list(KEYPAD_BUTTONS)})
    if machine.keys.fault:
        assert result["pack"] == []
        assert result["unknown"] == [{"n": name, "why": "no_response"} for name in KEYPAD_BUTTONS]
    else:
        assert [item["n"] for item in result["pack"] if item["vb"]] == [KEYPAD_BUTTONS[KEYPAD_STOP]]
    press(gateway, machine)
    assert gateway.admit("pads", "still-held")["reason"] == "stop_latched"
    machine.keys.fault = False
    machine.keys.pressed = 0
    gateway.poll()
    assert gateway.call("read", {"cmd": "started"})["state"] == "cancelled"
    assert gateway.admit("pads", "latched")["reason"] == "stop_latched"

    press(gateway, machine)
    refused = gateway.write("pads", {"msg": "ready", "for_ms": 200}, "reset-is-not-confirm")
    assert (refused["reason"], refused["field"]) == ("interlock", "owner_enable")


def test_keypad_spi_fault_cuts_and_latches(
    keypad: tuple[Gateway, KeypadMachine],
) -> None:
    gateway, machine = keypad
    press(gateway, machine)
    machine.lights.fault = True
    gateway.write("pads", {"msg": "ready", "for_ms": 200}, "fault")
    assert not machine.Pin[KEYPAD_ENABLE_PIN]() and machine.Pin[17]()
    assert not machine.lights.frames
    gateway.poll()
    assert gateway.call("read", {"cmd": "fault"})["state"] == "cancelled"
    assert gateway.admit("pads", "blocked")["reason"] == "stop_latched"
