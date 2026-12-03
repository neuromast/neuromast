"""MicroPython pin bindings for the three ESP32-C3 profiles."""

from firmware.esp32.limits import CONFIRM_MS, LAMP_MAX_ON_MS, PIXEL_GREEN

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.esp32._types import Esp32, Machine, NeoPixels, Reading

PROFILES = ("c3-button-led", "room-sensor", "cyberbrick-core")
BUTTON_PIN = 3
LAMP_PIN = 10
STOP_PIN = 1
CONTACT_PIN = 4
BOOT_BUTTON_PIN = 9
CYBERBRICK_PIXEL_PIN = 8
CYBERBRICK_BUTTON_PIN = BOOT_BUTTON_PIN


class RoomSensor:
    """Sample the chip's temperature and a normally open reed switch with explicit fault reasons."""

    def __init__(self, machine: "Machine", esp32: "Esp32") -> None:
        self._esp32 = esp32
        pin = machine.Pin
        self._button = pin(BOOT_BUTTON_PIN, pin.IN, pin.PULL_UP)
        self._contact = pin(CONTACT_PIN, pin.IN, pin.PULL_UP)

    def read(self, name: str) -> "Reading":
        try:
            if name == "temperature":
                value = self._esp32.mcu_temperature()
                return (
                    (value, None)
                    if -float("inf") < value < float("inf")
                    else (None, "out_of_range")
                )
            if name == "contact":
                return ("open" if self._contact() else "closed"), None
        except (OSError, ValueError, RuntimeError):
            return None, "no_response"
        raise KeyError(name)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        raise KeyError(ref)

    def button_pressed(self) -> bool:
        return not self._button()


class LightBoard:
    """Defer a signed pulse until its deadline is available in the node's command table."""

    def __init__(
        self,
        machine: "Machine",
        clock: "Callable[[], int]",
        button_pin: int,
        paint: "Callable[[bool], None]",
        *,
        cyberbrick: bool = False,
    ) -> None:
        pin = machine.Pin
        self._button = pin(button_pin, pin.IN, pin.PULL_UP)
        self._clock = clock
        self._paint = paint
        self._timer = machine.Timer(0)
        self._one_shot = machine.Timer.ONE_SHOT
        self.cyberbrick = cyberbrick
        self._sense = None if cyberbrick else pin(STOP_PIN, pin.IN, pin.PULL_UP)
        self.tripped = True
        self._permit_until = 0
        self._pending = False
        self._committed = False
        self._deadline: int | None = None
        self._cutoff_token: object | None = None
        self._paint(False)
        if self._sense is not None:
            self._sense.irq(handler=self._stop_edge, trigger=pin.IRQ_RISING)

    def _stop_edge(self, _: object) -> None:
        self.trip()

    def button_pressed(self) -> bool:
        return not self._button()

    def stop_closed(self) -> bool:
        return self._sense is None or not self._sense()

    @property
    def active(self) -> bool:
        return self._committed

    def confirm(self) -> None:
        """Permit one pulse from a fresh, local gesture."""
        if not self._committed and not self.tripped and self.stop_closed():
            self._permit_until = self._clock() + CONFIRM_MS

    def reset_stop(self) -> bool:
        if not self.stop_closed():
            return False
        self.tripped = False
        return True

    def trip(self) -> None:
        self.tripped = True
        self.drive("lamp", None)

    def read(self, name: str) -> "Reading":
        if name == "button":
            return self.button_pressed(), None
        if name == "local_stop":
            return ("open" if self.tripped or not self.stop_closed() else "closed"), None
        if name == "owner_enable":
            enabled = self._committed or self._clock() < self._permit_until
            return ("closed" if enabled else "open"), None
        raise KeyError(name)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        if ref != "lamp":
            raise KeyError(ref)
        if args is None:
            self._permit_until = 0
            self._pending = self._committed = False
            if self._deadline is not None:
                self._dark()
            return
        duration = args.get("for_ms")
        self._pending = (
            self._clock() < self._permit_until
            and type(duration) is int
            and 0 < duration <= LAMP_MAX_ON_MS
        )
        self._committed = self._pending
        self._permit_until = 0

    def apply(self, end: int) -> None:
        if not self._pending:
            return
        self._pending = False
        if self.tripped or not self.stop_closed() or (self.cyberbrick and self.button_pressed()):
            self.trip()
            return
        token = object()

        def cutoff(_: object) -> None:
            # Discard delayed callbacks from a previously stopped pulse. Avoid using the
            # shared tick accumulator from a soft IRQ, which can interrupt a clock read.
            if self._cutoff_token is token:
                self._dark()

        remaining = min(LAMP_MAX_ON_MS, end - self._clock())
        if remaining <= 0:
            return
        self._deadline = end
        self._cutoff_token = token
        self._timer.init(mode=self._one_shot, period=remaining, callback=cutoff, hard=False)
        if self._may_light():
            self._paint(True)
            # A scheduled callback may have run during the output driver call.
            if not self._may_light():
                self._paint(False)

    def _may_light(self) -> bool:
        deadline = self._deadline
        return (
            deadline is not None
            and self._clock() < deadline
            and not self.tripped
            and self.stop_closed()
        )

    def _dark(self) -> None:
        self._cutoff_token = None
        self._deadline = None
        self._paint(False)
        self._timer.deinit()


def button_led(machine: "Machine", clock: "Callable[[], int]") -> LightBoard:
    lamp = machine.Pin(LAMP_PIN, machine.Pin.OUT, value=0)

    def paint(on: bool) -> None:
        lamp.value(int(on))

    return LightBoard(machine, clock, BUTTON_PIN, paint)


def cyberbrick_core(
    machine: "Machine", clock: "Callable[[], int]", neopixel: "NeoPixels"
) -> LightBoard:
    pixel = neopixel.NeoPixel(machine.Pin(CYBERBRICK_PIXEL_PIN, machine.Pin.OUT, value=0), 1)

    def paint(on: bool) -> None:
        pixel[0] = (0, PIXEL_GREEN if on else 0, 0)
        pixel.write()

    return LightBoard(machine, clock, CYBERBRICK_BUTTON_PIN, paint, cyberbrick=True)
