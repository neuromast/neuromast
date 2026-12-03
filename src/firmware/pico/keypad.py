"""Scripted Pimoroni RGB Keypad Base input and gated APA102 light path."""

from firmware.pico.boards import LocallyConfirmed
from firmware.pico.limits import (
    KEYPAD_BRIGHTNESS,
    KEYPAD_CHANNEL,
    KEYPAD_MAX_ON_MS,
    KEYPAD_MESSAGES,
    KEYPAD_MIN_GAP_MS,
    KEYPAD_MIN_ON_MS,
    KEYPAD_POWER_UP_MS,
)

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import I2C, SPI, KeypadMachine, Reading

KEYPAD_SDA_PIN = 4
KEYPAD_SCL_PIN = 5
KEYPAD_ENABLE_PIN = 15
KEYPAD_SELECT_PIN = 17
KEYPAD_CLOCK_PIN = 18
KEYPAD_DATA_PIN = 19
KEYPAD_ADDRESS = 0x20
KEYPAD_I2C_TIMEOUT_US = 5_000
KEYPAD_STOP = 15
KEYPAD_BUTTONS = tuple(f"button_{index:02d}" for index in range(16))


class KeypadStatus(LocallyConfirmed):
    """Scan active-low pad inputs and light only preselected pads behind a power gate."""

    def __init__(
        self, machine: "KeypadMachine", clock: "Callable[[], int]", wait_ms: "Callable[[int], None]"
    ) -> None:
        super().__init__(machine, clock, "pads", KEYPAD_ENABLE_PIN)
        pin = machine.Pin
        self._inputs: I2C = machine.I2C(
            0,
            sda=pin(KEYPAD_SDA_PIN, pin.IN),
            scl=pin(KEYPAD_SCL_PIN, pin.IN),
            freq=400_000,
            timeout=KEYPAD_I2C_TIMEOUT_US,
        )
        self._select = pin(KEYPAD_SELECT_PIN, pin.OUT, value=1).value
        self._spi: SPI = machine.SPI(
            0,
            baudrate=1_000_000,
            sck=pin(KEYPAD_CLOCK_PIN, pin.IN),
            mosi=pin(KEYPAD_DATA_PIN, pin.IN),
            miso=None,
        )
        self._configured = False
        self._input_bytes = bytearray(2)
        self._buttons: int | None = None
        self._wait_ms = wait_ms
        self._frame = b""
        self._next_ms = 0

    def scan(self) -> None:
        """Read the two TCA9555 input registers once and cut power on a stop or fault."""
        try:
            if not self._configured:
                # Both TCA9555 direction registers must select inputs after a warm restart too.
                self._inputs.writeto_mem(KEYPAD_ADDRESS, 6, b"\xff\xff")
                self._configured = True
            data = self._input_bytes
            self._inputs.readfrom_mem_into(KEYPAD_ADDRESS, 0, data)
            self._buttons = ~(data[0] | (data[1] << 8))
        except OSError:
            self._configured = False
            self._buttons = None
        if self._buttons is None or self._buttons & (1 << KEYPAD_STOP):
            self._stop_opened(None)

    def stop_closed(self) -> bool:
        buttons = self._buttons
        return buttons is not None and not (buttons & (1 << KEYPAD_STOP)) and super().stop_closed()

    def reset_stop(self) -> bool:
        # Releasing the pad and resetting the latch never restores a prior confirmation.
        self._confirm_until = 0
        return super().reset_stop()

    def read(self, name: str) -> "Reading":
        if name in KEYPAD_BUTTONS:
            buttons = self._buttons
            if buttons is None:
                return None, "no_response"
            return bool(buttons & (1 << KEYPAD_BUTTONS.index(name))), None
        if name == "pads_ready":
            ready = self._committed or self._clock() >= self._next_ms
            return ("closed" if ready else "open"), None
        return super().read(name)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        if ref != "pads":
            raise KeyError(ref)
        message = args.get("msg") if args else None
        duration = args.get("for_ms") if args else None
        pads = KEYPAD_MESSAGES.get(message, ()) if isinstance(message, str) else ()
        valid = (
            bool(pads)
            and type(duration) is int
            and KEYPAD_MIN_ON_MS <= duration <= KEYPAD_MAX_ON_MS
            and self._clock() >= self._next_ms
        )
        if self._request(ref, valid):
            green = bytes((0xE0 | KEYPAD_BRIGHTNESS, 0, KEYPAD_CHANNEL, 0))
            dark = b"\xe0\x00\x00\x00"
            pixels = b"".join(
                green if index in pads else dark for index in range(len(KEYPAD_BUTTONS))
            )
            self._frame = bytes(4) + pixels + bytes(4)

    def apply(self, ref: str, end_ms: int) -> bool:
        if not super().apply(ref, end_ms):
            return False
        self._next_ms = end_ms + KEYPAD_MIN_GAP_MS
        try:
            self._wait_ms(KEYPAD_POWER_UP_MS)
            self.scan()
            if not self._can_act() or self._clock() >= end_ms:
                return False
            self._select(0)
            try:
                self._spi.write(self._frame)
            finally:
                self._select(1)
        except OSError:
            self._stop_opened(None)
            return False
        self.scan()
        return self._can_act() and self._clock() < end_ms
