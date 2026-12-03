"""A simulated light plant: an LED, the device's light sensor and a separate witness sensor.

Every constant here is scripted. Nothing has been measured on a board.

The model. Each sensor reports the light it collected over the last ``WINDOW_MS`` before the
read, as a 16-bit count:

    reading = AMBIENT + GAIN * (LED on-time inside the last WINDOW_MS) + noise

``noise`` is a whole number from ``-NOISE`` to ``NOISE``, fixed by the seed, the sensor's name
and the read time on the device clock. So a run is repeatable however often anything reads.
The LED's on-time is when current flows: its GPIO is high and stop contact A, in series with
it, is closed. The board's device timer drops the GPIO at the deadline whether or not the
gateway or an agent is still running. On an RP2 that is ``machine.Timer(-1)``, MicroPython's
software timer, with a hard-interrupt callback; here it is a scripted fake fired by the clock.
"""

import json
import random
from collections.abc import Callable

from firmware.pico.boards import BRICKS_BUTTON_PIN, LAMP_PIN, StoppedOutputs
from firmware.pico.deploy import manifest_for
from firmware.pico.limits import LAMP_MAX_ON_MS
from tests.firmware.fakes import ADC, Machine, Pin

PROFILE = "light-loop"
LIGHT_ADC_PIN = 26
AMBIENT = 4_000
"""Counts from room light alone (scripted)."""
GAIN = 100
"""Counts per millisecond of LED on-time inside the window (scripted)."""
WINDOW_MS = 1_000
"""How far back each reading collects light (scripted)."""
NOISE = 200
"""The largest noise, in counts, either way (scripted)."""
TOP = 65_535


def manifest() -> bytes:
    """The bench LED's sheet without its per-pulse owner_enable, plus one light reading.

    No light-loop firmware profile is built yet. The cap, duty and window are the bench LED's.
    """
    sheet = json.loads(manifest_for("bench-led"))
    sheet["title"] = "Light-loop LED and light sensor (simulated)"
    sheet["version"] = {"model": f"nm-{PROFILE}@0.1.0"}
    sheet["actions"]["lamp"]["nm:interlocks"] = ["series_stop"]
    sheet["actions"]["lamp"]["nm:couples"] = ["light"]  # the lamp moves the light reading
    sheet["properties"]["light"] = {
        "type": "integer",
        "minimum": 0,
        "maximum": TOP,
        "readOnly": True,
        "nm:type": "measure",
        "nm:kind": "measured",
        "nm:fresh": {"period_s": 0.25, "max_age_s": 1},
    }
    return (json.dumps(sheet, separators=(",", ":")) + "\n").encode()


def high_ms(edges: list[tuple[int, bool]], start: int, end: int) -> int:
    """Milliseconds a trace of level changes spent high between `start` and `end`."""
    total = 0
    since: int | None = None
    for at, high in [*edges, (end, False)]:
        if high and since is None:
            since = at
        elif not high and since is not None:
            total += max(0, min(at, end) - max(since, start))
            since = None
    return total


class LightPlant:
    """The LED's current path and the light both sensors see.

    Current flows only while the GPIO is high **and** stop contact A, in series with the LED,
    is closed. Opening contact A removes the light whatever the GPIO or firmware is doing.
    """

    def __init__(self, clock: Callable[[], int], seed: int) -> None:
        self.clock = clock
        self.seed = seed
        self.gpio = False
        self.contact_a = True
        self.lit_edges: list[tuple[int, bool]] = []

    @property
    def lit(self) -> bool:
        return self.gpio and self.contact_a

    def set_gpio(self, high: bool) -> None:
        self._change(lambda: setattr(self, "gpio", high))

    def set_contact_a(self, closed: bool) -> None:
        """Move the load pole of the stop, which no firmware reads."""
        self._change(lambda: setattr(self, "contact_a", closed))

    def _change(self, move: Callable[[], None]) -> None:
        before = self.lit
        move()
        if self.lit != before:
            self.lit_edges.append((self.clock(), self.lit))

    def lit_ms(self, start: int, end: int) -> int:
        return high_ms(self.lit_edges, start, end)

    def reading(self, sensor: str) -> int:
        now = self.clock()
        noise = random.Random(f"{self.seed}:{sensor}:{now}").randint(-NOISE, NOISE)
        light = AMBIENT + GAIN * self.lit_ms(now - WINDOW_MS, now) + noise
        return max(0, min(TOP, light))


class LoggedPin(Pin):
    """A scripted output pin that keeps the device time of each change and feeds the load."""

    def __init__(self, clock: Callable[[], int], plant: LightPlant) -> None:
        super().__init__(0)
        self.clock = clock
        self.plant = plant
        self.edges: list[tuple[int, bool]] = []

    def value(self, level: int, /) -> None:
        if bool(level) != bool(self.level):
            self.edges.append((self.clock(), bool(level)))
        super().value(level)
        self.plant.set_gpio(bool(level))

    def high_ms(self, start: int, end: int) -> int:
        """Milliseconds the GPIO was high between `start` and `end`."""
        return high_ms(self.edges, start, end)


class Sensor(ADC):
    """A light sensor's 16-bit count, read from the plant at the moment it is asked."""

    def __init__(self, plant: LightPlant, name: str) -> None:
        super().__init__()
        self.plant = plant
        self.name = name

    def read_u16(self) -> int:
        return self.plant.reading(self.name)


class LightBoard(StoppedOutputs):
    """The bench LED's stop and timed cutoff, with no per-pulse press, and a light input.

    The owner's button only clears the stop latch. Pulses come inside the window the owner
    armed at the authority, so the device keeps only its own cap, duty and stop.
    """

    def __init__(self, machine: Machine, clock: Callable[[], int]) -> None:
        super().__init__(machine, clock, {"lamp": LAMP_PIN})
        digital = machine.Pin
        self._button = digital(BRICKS_BUTTON_PIN, digital.IN, digital.PULL_DOWN)
        self._light = machine.ADC(LIGHT_ADC_PIN)

    def button_pressed(self) -> bool:
        return bool(self._button())

    def read(self, name: str) -> tuple[int | bool | str | None, str | None]:
        if name == "light":
            return self._light.read_u16(), None
        if name == "button":
            return self.button_pressed(), None
        if name == "series_stop":
            return ("closed" if self._can_act() else "open"), None
        raise KeyError(name)

    def drive(self, ref: str, args: dict[str, int | bool | str] | None) -> None:
        duration = args.get("for_ms") if args else None
        valid = type(duration) is int and 0 < duration <= LAMP_MAX_ON_MS
        self._outputs[ref].request(valid and self._can_act())


def build(
    machine: Machine, clock: Callable[[], int], seed: int
) -> tuple[LightBoard, LightPlant, LoggedPin]:
    """Wire the LED pin and the device's sensor to one plant, then build the board on them."""
    plant = LightPlant(clock, seed)
    led = LoggedPin(clock, plant)
    machine.Pin.by_number[LAMP_PIN] = led
    machine.adcs[LIGHT_ADC_PIN] = Sensor(plant, "device")
    return LightBoard(machine, clock), plant, led
