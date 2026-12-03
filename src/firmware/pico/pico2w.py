"""Run the shared Pico profiles on a Raspberry Pi Pico 2 W (RP2350) through a pin adapter.

Scripted only: never run on a board. The profiles in `boards.py`, `bench.py` and `keypad.py`
stay byte for byte the Pico H code, so a Pico H bundle and its digest do not change. A Pico 2 W
bundle boots `pico2w_main.py`, which checks the MicroPython image, then hands the shared loop a
`machine` whose pins differ in three ways:

- GP23, GP24, GP25 and GP29 belong to the CYW43439 wireless chip (power, SPI data and
  interrupt, chip select, and SPI clock shared with the VSYS/3 ADC sense). Any request for one
  is refused. The onboard LED is the wireless chip's WL_GPIO0, `Pin("LED")`, never GP25.
- RP2350-E9: on the A2 stepping, a Bank 0 input whose input buffer is enabled can leak up to
  120 uA high-side, so an internal pull-down cannot hold a released pin low; the pin sits near
  2 V and reads high. Raspberry Pi fixed it in A4, but a board may carry A2 or A3, so this
  adapter assumes every stepping is affected. The stop sense becomes active-low: the contact
  switches GP16 to GND and the internal pull-up holds it high when open. Leakage can only push
  the pin up, so an open, broken or unwired stop always reads open.
- The carrier's pairing button on GP10 is wired active-high and cannot be inverted. It needs an
  external pull-down of 8.2 kOhm or less (Raspberry Pi's erratum figure). At its first released
  sample after boot the adapter swaps in the internal pull-up for one read: a pin that still
  reads low has a pull-down far stronger than the pull-up. If it reads high, the button stays
  released for the rest of that boot, which grants nothing: no pairing window, confirmation
  or stop reset.

Any other request for an internal pull-down is refused, so new code cannot rely on one.
"""

import os

from firmware.pico import main as shared
from firmware.pico.boards import BRICKS_BUTTON_PIN, STOP_SENSE_PIN

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import (
        ADC,
        I2C,
        SPI,
        Machine,
        Pin,
        PinFactory,
        TimerFactory,
        Watchdog,
    )

# The Pico 2 W's internal wireless pins: WL_ON, WL_D, WL_CS and WL_CLK with VSYS/3 sense.
RESERVED_PINS = (23, 24, 25, 29)
BOARD_NAME = "Raspberry Pi Pico 2 W"  # MicroPython's MICROPY_HW_BOARD_NAME for RPI_PICO2_W.


class ActiveLowStop:
    """Present a GND-switched stop contact with the Pico H logic, where 1 means closed."""

    def __init__(self, factory: "PinFactory", pin: "Pin") -> None:
        self._pin = pin
        self._falling = factory.IRQ_FALLING
        self._rising = factory.IRQ_RISING

    def __call__(self) -> int:
        return 0 if self._pin() else 1

    def value(self, level: int) -> None:
        raise ValueError("the stop sense is an input")

    def irq(self, *, handler: "Callable[[object], None]", trigger: int, hard: bool) -> object:
        if trigger != self._falling:
            raise ValueError("the stop sense only reports its contact opening")
        # The contact opening releases the pin to the pull-up: a rising edge.
        return self._pin.irq(handler=handler, trigger=self._rising, hard=hard)


class ProbedButton:
    """Trust the active-high carrier button only after its external pull-down shows itself."""

    def __init__(self, factory: "PinFactory", number: int) -> None:
        self._factory = factory
        self._number = number
        self._pin = factory(number, factory.IN, factory.PULL_DOWN)
        self.verified = False
        self.failed = False

    def __call__(self) -> int:
        if self.failed:
            return 0
        level = self._pin()
        if level or self.verified:
            return level
        # First released sample: only a strong external pull-down holds the pin low against
        # the internal pull-up. A press at this instant also fails the probe, until reboot.
        factory = self._factory
        held_low = not factory(self._number, factory.IN, factory.PULL_UP)()
        self._pin = factory(self._number, factory.IN, factory.PULL_DOWN)
        self.verified = held_low
        self.failed = not held_low
        return 0

    def value(self, level: int) -> None:
        raise ValueError("the pairing button is an input")

    def irq(self, *, handler: "Callable[[object], None]", trigger: int, hard: bool) -> object:
        raise ValueError("the pairing button is polled")


class Pico2WPins:
    """machine.Pin for the Pico 2 W: refuse wireless pins and internal pull-downs."""

    def __init__(self, factory: "PinFactory") -> None:
        self._factory = factory
        self.IN = factory.IN
        self.OUT = factory.OUT
        self.PULL_DOWN = factory.PULL_DOWN
        self.PULL_UP = factory.PULL_UP
        self.IRQ_FALLING = factory.IRQ_FALLING
        self.IRQ_RISING = factory.IRQ_RISING
        self.button: ProbedButton | None = None

    def __call__(self, number: int, mode: int, pull: int | None = None, *, value: int = 0) -> "Pin":
        if number in RESERVED_PINS:
            raise ValueError(f"GP{number} belongs to the Pico 2 W wireless chip")
        factory = self._factory
        if pull != factory.PULL_DOWN:
            return factory(number, mode, pull, value=value)
        if mode == factory.IN and number == STOP_SENSE_PIN:
            return ActiveLowStop(factory, factory(number, factory.IN, factory.PULL_UP))
        if mode == factory.IN and number == BRICKS_BUTTON_PIN:
            if self.button is None:
                self.button = ProbedButton(factory, number)
            return self.button
        raise ValueError(f"GP{number}: no internal pull-down on the Pico 2 W (RP2350-E9)")


class Pico2WMachine:
    """Forward machine to the image, with Pico 2 W pins and ADC refusals."""

    def __init__(self, machine: "Machine") -> None:
        self._machine = machine
        self.Pin = Pico2WPins(machine.Pin)

    @property
    def Timer(self) -> "TimerFactory":
        return self._machine.Timer

    def ADC(self, pin: int) -> "ADC":
        if pin in RESERVED_PINS:
            raise ValueError(f"GP{pin} is the Pico 2 W wireless clock and VSYS sense")
        return self._machine.ADC(pin)

    def I2C(
        self, bus: int, *, sda: "Pin", scl: "Pin", freq: int, timeout: int | None = None
    ) -> "I2C":
        # Pass on exactly the arguments the profile gave, so the image applies its own defaults.
        # The bus constructors differ by profile, so they are looked up untyped.
        open_bus: Callable[..., I2C] = getattr(self._machine, "I2C")  # noqa: B009
        if timeout is None:
            return open_bus(bus, sda=sda, scl=scl, freq=freq)
        return open_bus(bus, sda=sda, scl=scl, freq=freq, timeout=timeout)

    def SPI(self, bus: int, *, baudrate: int, sck: "Pin", mosi: "Pin", miso: None) -> "SPI":
        open_bus: Callable[..., SPI] = getattr(self._machine, "SPI")  # noqa: B009
        return open_bus(bus, baudrate=baudrate, sck=sck, mosi=mosi, miso=miso)

    def WDT(self, *, timeout: int) -> "Watchdog":
        return self._machine.WDT(timeout=timeout)

    def disable_irq(self) -> int:
        return self._machine.disable_irq()

    def enable_irq(self, state: int) -> None:
        self._machine.enable_irq(state)


def install(loop: object) -> None:
    """Make the shared loop's `__import__("machine")` return one Pico 2 W adapter."""
    original: Callable[[str], object] = getattr(loop, "__import__", __import__)
    adapted: list[Pico2WMachine] = []

    def adapted_import(name: str) -> object:
        module = original(name)
        if name != "machine":
            return module
        if not adapted:
            adapted.append(Pico2WMachine(module))  # pyright: ignore[reportArgumentType]
        return adapted[0]

    # Only explicit __import__ calls in the loop module see this; import statements do not.
    setattr(loop, "__import__", adapted_import)  # noqa: B010


def boot(root: str = "") -> None:
    """Refuse any image but the Pico 2 W's, then run the shared loop on adapted pins."""
    name = os.uname().machine
    if not name.startswith(BOARD_NAME + " with RP2350"):
        raise RuntimeError("this bundle is for a Pico 2 W; the image reports " + name)
    install(shared)
    shared.run(root)
