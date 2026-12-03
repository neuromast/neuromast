"""The light-loop sample's plant model and sheet say what its README says. Simulated only."""

import importlib.util
import json
from pathlib import Path
from typing import Any

from firmware.pico.boards import LAMP_PIN, STOP_SENSE_PIN
from firmware.pico.deploy import manifest_for
from neuromast.sim.port import Clock
from tests.firmware.fakes import Machine

SOURCE = Path(__file__).resolve().parents[2] / "examples/pico/light-loop/light_plant.py"


def load() -> Any:
    spec = importlib.util.spec_from_file_location("light_plant", SOURCE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_reading_is_ambient_plus_gain_times_on_time_in_the_window_plus_bounded_noise() -> None:
    plant = load()
    clock = Clock(100_000)
    light = plant.LightPlant(clock, 7)
    led = plant.LoggedPin(clock, light)
    span = range(plant.AMBIENT - plant.NOISE, plant.AMBIENT + plant.NOISE + 1)
    assert light.reading("device") in span
    led.value(1)
    clock.ms += 320
    led.value(0)
    clock.ms += 280
    assert light.reading("device") - plant.GAIN * 320 in span
    clock.ms += plant.WINDOW_MS - 600 + 160  # half the pulse has left the window
    assert light.reading("device") - plant.GAIN * 160 in span
    clock.ms += 1_000
    assert light.reading("device") in span


def test_noise_depends_only_on_seed_sensor_and_time() -> None:
    plant = load()
    clock = Clock(100_000)
    one, two = plant.LightPlant(clock, 7), plant.LightPlant(clock, 7)
    assert [one.reading("witness") for _ in range(3)] == [two.reading("witness")] * 3
    readings = {plant.LightPlant(clock, seed).reading("device") for seed in range(20)}
    assert len(readings) > 1


def test_the_sheet_is_the_bench_leds_without_per_pulse_confirmation() -> None:
    plant = load()
    sheet = json.loads(plant.manifest())
    bench = json.loads(manifest_for("bench-led"))
    lamp = sheet["actions"]["lamp"]
    assert lamp["nm:interlocks"] == ["series_stop"]
    assert lamp["nm:couples"] == ["light"]  # so a watch on light ignores the lamp's own pulses
    assert lamp["nm:limits"] == bench["actions"]["lamp"]["nm:limits"]
    assert lamp["input"] == bench["actions"]["lamp"]["input"]
    assert sheet["properties"]["light"]["nm:kind"] == "measured"


def test_the_board_stays_dark_with_the_stop_open_and_cuts_when_it_opens() -> None:
    plant = load()
    clock = Clock(100_000)
    machine = Machine(clock)
    board, light, _ = plant.build(machine, clock, 7)
    led, sense = machine.Pin[LAMP_PIN], machine.Pin[STOP_SENSE_PIN]
    assert board.read("series_stop") == ("open", None)  # the sense input reads low
    board.drive("lamp", {"for_ms": 300})
    assert not board.apply("lamp", clock.ms + 300) and not led()
    sense.value(1)
    assert board.reset_stop() and board.read("series_stop") == ("closed", None)
    board.drive("lamp", {"for_ms": 900})  # over the cap: never requested
    assert not board.apply("lamp", clock.ms + 900) and not led()
    board.drive("lamp", {"for_ms": 300})
    assert board.apply("lamp", clock.ms + 300) and led() and light.lit
    sense.value(0)  # the stop opens mid-pulse: pole B's interrupt drops the GPIO
    light.set_contact_a(False)  # and pole A breaks the LED current
    assert not led() and not light.lit and board.read("series_stop") == ("open", None)


def test_contact_a_removes_the_light_while_the_gpio_stays_high() -> None:
    """Pole A works without firmware: with the sense input still closed, the GPIO stays high
    and the light goes all the same. The witness sees only what the current path does."""
    plant = load()
    clock = Clock(100_000)
    machine = Machine(clock)
    board, light, pin = plant.build(machine, clock, 7)
    led = machine.Pin[LAMP_PIN]
    machine.Pin[STOP_SENSE_PIN].value(1)
    assert board.reset_stop()
    board.drive("lamp", {"for_ms": 400})
    assert board.apply("lamp", clock.ms + 400) and led() and light.lit
    clock.ms += 100
    light.set_contact_a(False)
    clock.ms += 300
    assert led() and not light.lit  # firmware still drives the pin; no current flows
    assert board.read("series_stop") == ("closed", None)
    assert pin.high_ms(0, clock.ms) == 400 and light.lit_ms(0, clock.ms) == 100
    clock.ms += 200
    witness = plant.Sensor(light, "witness").read_u16()
    assert witness - plant.GAIN * 100 in range(
        plant.AMBIENT - plant.NOISE, plant.AMBIENT + plant.NOISE + 1
    )
