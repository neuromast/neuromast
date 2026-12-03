"""Scripted Pico pins and byte streams for the CPython firmware tests."""

from __future__ import annotations

from collections.abc import Callable
from types import ModuleType
from typing import TYPE_CHECKING

from firmware.pico._types import Pin as PinPort
from firmware.pico.main import Firmware
from firmware.pico.status import INIT
from neuromast.node.core import Node
from neuromast.sim.plant import FW, MANIFEST, Plant
from neuromast.sim.port import Clock, Memory, SimPort, Store

if TYPE_CHECKING:
    from firmware.pico.boards import DHT11, Board, PicoBricksRead
    from firmware.pico.status import StatusDisplay


class USBWire:
    """Queue input and deliberately accept only short writes."""

    def __init__(self) -> None:
        self.incoming = b""
        self.outgoing = b""

    def read(self, n: int, /) -> bytes:
        data = self.incoming[:n]
        self.incoming = self.incoming[n:]
        return data

    def write(self, data: bytes, /) -> int:
        size = min(len(data), 17)
        self.outgoing += data[:size]
        return size

    def ready(self) -> bool:
        return bool(self.incoming)


class FixtureBoard(Plant):
    """Expose the scripted plant through the firmware's physical-control interface."""

    def button_pressed(self) -> bool:
        return self.button

    def stop_closed(self) -> bool:
        return True


class PicoPort(SimPort):
    """Give C1's host-side test driver a port backed by the firmware loop."""

    def __init__(
        self,
        clock: Clock,
        store: Store,
        rand: Callable[[int], bytes],
        *,
        board: Board | None = None,
        manifest: bytes = MANIFEST,
        acting: bool = False,
        periods: dict[int, list[str]] | None = None,
        status: StatusDisplay | None = None,
        observed: PicoBricksRead | None = None,
    ) -> None:
        self.clock = clock
        self.store = store
        self.rand = rand
        self.plant = FixtureBoard()
        self.board = board if board is not None else self.plant
        self.manifest = manifest
        self.acting = acting
        self.periods = periods
        self.status = status
        self.observed = observed
        self.reboot()

    def reboot(self) -> None:
        self.clock.restart()
        self.node = Node(self.manifest, FW, self.board, self.clock, self.store, self.rand)
        self.wire = USBWire()
        self.firmware = Firmware(
            self.node,
            self.board,
            self.clock,
            self.wire,
            self.wire,
            self.wire.ready,
            acting=self.acting,
            periods=self.periods,
            status=self.status,
        )
        if self.status is not None and self.observed is not None:
            self.status.start(self.node, self.observed)

    def write(self, data: bytes) -> None:
        self.wire.incoming += data

    def read(self) -> bytes:
        self.firmware.step()
        while self.wire.ready():
            self.firmware.step()
        data = self.wire.outgoing
        self.wire.outgoing = b""
        return data


class Pin:
    """Store a pin's level and count its rising edges."""

    def __init__(self, level: int) -> None:
        self.level = level
        self.rises = 0
        self.falling: Callable[[object], None] | None = None
        self.rising: Callable[[object], None] | None = None

    def __call__(self) -> int:
        return self.level

    def value(self, level: int, /) -> None:
        if level and not self.level:
            self.rises += 1
        previous = self.level
        self.level = level
        if previous and not level and self.falling is not None:
            self.falling(self)
        if level and not previous and self.rising is not None:
            self.rising(self)

    def irq(self, *, handler: Callable[[object], None], trigger: int, hard: bool) -> None:
        assert trigger in (Pins.IRQ_FALLING, Pins.IRQ_RISING) and hard
        if trigger == Pins.IRQ_FALLING:
            self.falling = handler
        else:
            self.rising = handler


class Pins:
    """Provide the constructor and pull constants of machine.Pin."""

    IN: int = 0
    OUT: int = 1
    PULL_DOWN: int = 2
    PULL_UP: int = 3
    IRQ_FALLING: int = 4
    IRQ_RISING: int = 8

    def __init__(self) -> None:
        self.by_number: dict[int, Pin] = {}
        self.outputs: set[int] = set()
        self.pulls: dict[int, int | None] = {}  # Each input pin's latest pull.
        self.log: list[tuple[str, int]] = []  # ("pin" | "adc", GPIO) in the order configured.

    def __call__(self, number: int, mode: int, pull: int | None = None, *, value: int = 0) -> Pin:
        self.log.append(("pin", number))
        if mode == self.OUT:
            self.outputs.add(number)
        else:
            self.pulls[number] = pull
        if number not in self.by_number:
            self.by_number[number] = Pin(1 if pull == self.PULL_UP else value)
        elif mode == self.OUT:
            self.by_number[number].value(value)
        return self.by_number[number]

    def __getitem__(self, number: int) -> Pin:
        return self.by_number[number]


class Pad(Pin):
    """An RP2350 Bank 0 input pad: its contact, pulls, an external pull-down and RP2350-E9.

    `wire(None)` leaves the contact open; `wire(0)` and `wire(1)` switch it to GND or 3V3.
    On the A2 stepping a released node that was high stays high against the internal
    pull-down (E9's high-side leak). The pull-up and a strong external pull-down still win.
    """

    def __init__(self, *, a2: bool = True, external_pulldown: bool = False) -> None:
        super().__init__(0)
        self.a2 = a2
        self.external_pulldown = external_pulldown
        self.contact: int | None = None
        self.pull: int | None = None

    def value(self, level: int, /) -> None:
        raise AssertionError("an input pad is never driven")

    def wire(self, contact: int | None) -> None:
        self.contact = contact
        self._settle()

    def configure(self, pull: int | None) -> None:
        self.pull = pull
        self._settle()

    def _settle(self) -> None:
        if self.contact is not None:
            high = bool(self.contact)
        elif self.external_pulldown:
            high = False
        elif self.pull == Pins.PULL_UP:
            high = True
        else:
            high = bool(self.level) and self.a2
        Pin.value(self, int(high))


class PadPins(Pins):
    """machine.Pin whose listed GPIOs are input pads."""

    def __init__(self, pads: dict[int, Pad]) -> None:
        super().__init__()
        self.pads = pads

    def __call__(self, number: int, mode: int, pull: int | None = None, *, value: int = 0) -> Pin:
        pad = self.pads.get(number)
        if pad is None:
            return super().__call__(number, mode, pull, value=value)
        assert mode == self.IN
        pad.configure(pull)
        self.by_number[number] = pad
        return pad


class ADC:
    """Return a scripted ADC sample or signal loss of the sensor.

    With `open` set, the input is an open circuit: it reads `pulled_low` while its pin has the
    internal pull-down, `pulled_high` with the pull-up and `floating` otherwise. The defaults are
    shaped like the owner's open PicoBricks soil socket (real medians, 27 Nov).
    """

    def __init__(self, pins: Pins | None = None, number: int = -1) -> None:
        self.raw: int | None = 0
        self.pins = pins
        self.number = number
        self.open = False
        self.floating = 4_100
        self.pulled_low = 288
        self.pulled_high = 65_535
        self.queue: list[int | None] = []  # Next conversions, before `raw`; None fails one.
        self.conversions = 0

    def read_u16(self) -> int:
        self.conversions += 1
        if self.queue:
            sample = self.queue.pop(0)
            if sample is None:
                raise OSError("scripted ADC conversion failure")
            return sample
        if self.raw is None:
            raise OSError("ADC unavailable")
        if self.open:
            pull = None if self.pins is None else self.pins.pulls.get(self.number)
            if pull == Pins.PULL_DOWN:
                return self.pulled_low
            return self.pulled_high if pull == Pins.PULL_UP else self.floating
        return self.raw


class WDT:
    """Record watchdog refreshes without starting a timer."""

    def __init__(self, timeout: int) -> None:
        self.timeout = timeout
        self.feeds = 0

    def feed(self) -> None:
        self.feeds += 1


class Timer:
    """Capture the hard timer callback so a test can trigger it without USB."""

    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        self.clock = clock
        self.deadline_ms = 0
        self.period_ms = 0
        self.callback: Callable[[object], None] | None = None

    def init(
        self, *, mode: int, period: int, callback: Callable[[object], None], hard: bool
    ) -> None:
        assert mode == Timers.ONE_SHOT and hard
        self.period_ms = period
        self.deadline_ms = self.clock() + period
        self.callback = callback

    def deinit(self) -> None:
        self.callback = None

    def fire(self) -> None:
        callback = self.callback
        self.callback = None
        assert callback is not None
        callback(self)


class Timers:
    """Create fake RP2 one-shot timers."""

    ONE_SHOT: int = 0

    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        self.clock = clock
        self.created: list[Timer] = []

    def __call__(self, number: int, /) -> Timer:
        assert number == -1
        timer = Timer(self.clock)
        self.created.append(timer)
        return timer


class Machine:
    """Script machine's pins, ADCs and watchdog."""

    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        self.Pin = Pins()
        self.Timer = Timers(clock)
        self.adcs: dict[int, ADC] = {}
        self.watchdog: WDT | None = None

    def ADC(self, pin: int, /) -> ADC:
        if pin not in self.adcs:
            self.Pin.log.append(("adc", pin))
            self.adcs[pin] = ADC(self.Pin, pin)
        return self.adcs[pin]

    def I2C(self, bus: int, /, *, sda: PinPort, scl: PinPort, freq: int) -> object:
        return (bus, sda, scl, freq)

    def WDT(self, *, timeout: int) -> WDT:
        self.watchdog = WDT(timeout)
        return self.watchdog

    def disable_irq(self) -> int:
        return 0

    def enable_irq(self, state: int, /) -> None:
        assert state == 0


class PadMachine(Machine):
    """A Pico whose listed GPIOs are RP2350 input pads."""

    def __init__(self, pads: dict[int, Pad], clock: Callable[[], int] = lambda: 0) -> None:
        super().__init__(clock)
        self.Pin = PadPins(pads)


class DHT:
    """Supply a new DHT11 reading or a failed acquisition."""

    def __init__(self) -> None:
        self.measures = 0
        self.connected = True
        self.checksum_ok = True

    def measure(self) -> None:
        self.measures += 1
        if not self.connected:
            raise OSError("DHT unavailable")
        if not self.checksum_ok:
            # MicroPython's drivers/dht/dht.py raises a bare Exception when the bytes do not sum.
            raise Exception("checksum error")

    def temperature(self) -> int:
        return 22

    def humidity(self) -> int:
        return 57


def module(name: str, **attributes: object) -> ModuleType:
    """Build an importable fake with the supplied module attributes."""
    fake = ModuleType(name)
    for key, value in attributes.items():
        setattr(fake, key, value)
    return fake


def dht_module(driver: DHT11) -> ModuleType:
    """Expose a scripted DHT11 as MicroPython's dht module."""

    def sensor(_pin: Pin) -> DHT11:
        return driver

    return module("dht", DHT11=sensor)


def pico_port(board: Board, clock: Clock, manifest: bytes, *, acting: bool) -> PicoPort:
    """Use deterministic nonces and an empty store for an on-wire test."""
    return PicoPort(clock, Memory(), bytes, board=board, manifest=manifest, acting=acting)


class KeypadInputs:
    """Script the TCA9555 input registers, with one active-low bit per pad."""

    def __init__(self) -> None:
        self.pressed = 0
        self.fault = False
        self.input_mode = False

    def writeto_mem(self, address: int, register: int, data: bytes, /) -> None:
        assert (address, register, data) == (0x20, 6, b"\xff\xff")
        self.input_mode = True

    def readfrom_mem_into(self, address: int, register: int, data: bytearray, /) -> None:
        assert (address, register, len(data)) == (0x20, 0, 2)
        assert self.input_mode
        if self.fault:
            raise OSError("scripted keypad read failure")
        data[:] = (0xFFFF ^ self.pressed).to_bytes(2, "little")


class KeypadLights:
    """Record full frames and show their lit indices only while the gate is powered."""

    def __init__(self, pins: Pins) -> None:
        self.pins = pins
        self.frames: list[bytes] = []
        self.fault = False

    def write(self, data: bytes, /) -> None:
        assert not self.pins[17]() and self.pins[15]()
        if self.fault:
            raise OSError("scripted keypad write failure")
        self.frames.append(data)

    @property
    def lit(self) -> set[int]:
        if not self.pins[15]() or not self.frames:
            return set()
        data = self.frames[-1]
        return {index for index in range(16) if data[6 + 4 * index]}


class KeypadMachine(Machine):
    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        super().__init__(clock)
        self.keys = KeypadInputs()
        self.lights = KeypadLights(self.Pin)

    def I2C(
        self, bus: int, /, *, sda: PinPort, scl: PinPort, freq: int, timeout: int = 50_000
    ) -> KeypadInputs:
        assert (bus, sda, scl, freq, timeout) == (0, self.Pin[4], self.Pin[5], 400_000, 5_000)
        return self.keys

    def SPI(
        self, bus: int, /, *, baudrate: int, sck: PinPort, mosi: PinPort, miso: None
    ) -> KeypadLights:
        assert (bus, baudrate, sck, mosi, miso) == (0, 1_000_000, self.Pin[18], self.Pin[19], None)
        return self.lights


# MicroPython's rp2 I2C gives a whole transfer this long unless the caller sets `timeout`.
DEFAULT_I2C_TIMEOUT_US = 50_000


def transfer_us(size: int, freq: int) -> int:
    """Scripted time for one write: the address byte and each data byte take nine clocks."""
    return (size + 1) * 9 * 1_000_000 // freq


class Panel:
    """Script an SSD1306 at 0x3C: decode its command stream, keep its pages, fail on request.

    A write that would take longer than the bus timeout raises ETIMEDOUT, as a 1 KB frame at
    100 kHz did on the owner's panel (real, 27 Nov). Its bus rate and timeout are those of the
    last `I2C(0, ...)` the firmware opened.
    """

    def __init__(self) -> None:
        self.freq = 400_000
        self.timeout_us = DEFAULT_I2C_TIMEOUT_US
        self.pages = [bytearray(128) for _ in range(8)]
        self.on = False
        self.inits = 0
        self.addresses: set[int] = set()
        self.sizes: list[int] = []
        self.attempts = 0
        self.fault: int | None = None
        self.log: list[str] | None = None
        self._columns = (0, 127)
        self._rows = (0, 7)
        self._column = self._row = 0

    def _transaction(self, address: int, size: int) -> None:
        self.attempts += 1
        self.addresses.add(address)
        if self.log is not None:
            self.log.append("bus")
        if self.fault is not None:
            raise OSError(self.fault, "scripted I2C failure")
        if transfer_us(size, self.freq) > self.timeout_us:
            raise OSError(110, "scripted I2C timeout: the write outlasts the bus timeout")
        self.sizes.append(size)

    def clocked(self, freq: int, timeout: int) -> Panel:
        """Take the rate and timeout of a newly opened bus, which the panel shares."""
        self.freq, self.timeout_us = freq, timeout
        return self

    def writeto(self, address: int, data: bytes | bytearray, /) -> int:
        self._transaction(address, len(data))
        assert data[0] == 0x00
        commands = bytes(data[1:])
        if commands == INIT[1:]:
            self.inits += 1
            self.on = True
            return 1
        assert len(commands) == 6 and commands[0] == 0x21 and commands[3] == 0x22
        self._columns, self._rows = (commands[1], commands[2]), (commands[4], commands[5])
        self._column, self._row = commands[1], commands[4]
        return 1

    def writevto(self, address: int, vector: list[bytes | memoryview], /) -> int:
        control, data = vector
        self._transaction(address, len(control) + len(data))
        assert bytes(control) == b"\x40" and self.on
        for byte in bytes(data):
            self.pages[self._row][self._column] = byte
            self._column += 1
            if self._column > self._columns[1]:
                self._column = self._columns[0]
                self._row = self._row + 1 if self._row < self._rows[1] else self._rows[0]
        return 1

    @property
    def text(self) -> list[str]:
        """What the panel shows, one string per eight-pixel row (see `Canvas`)."""
        return [
            "".join(chr(page[8 * i]) if page[8 * i] else " " for i in range(16)).rstrip()
            for page in self.pages
        ]


class Canvas:
    """Stand in for framebuf: one character code per eight-pixel cell, so `Panel` can read it."""

    def __init__(self, buffer: bytearray, width: int, height: int, format: int, /) -> None:
        assert (len(buffer), width, height, format) == (128, 128, 8, 0)
        self.buffer = buffer

    def fill(self, colour: int, /) -> None:
        assert colour == 0
        self.buffer[:] = bytes(len(self.buffer))

    def text(self, message: str, x: int, y: int, /) -> None:
        assert (x, y) == (0, 0) and len(message) <= 16
        for index, char in enumerate(message):
            self.buffer[8 * index] = ord(char)


FRAMEBUF = module("framebuf", MONO_VLSB=0, FrameBuffer=Canvas)


class ScreenMachine(Machine):
    """A Pico whose I2C0 on GP4 and GP5 carries the scripted panel."""

    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        super().__init__(clock)
        self.panel = Panel()

    def I2C(
        self, bus: int, /, *, sda: PinPort, scl: PinPort, freq: int, timeout: int = 50_000
    ) -> Panel:
        assert (bus, sda, scl, freq, timeout) == (0, self.Pin[4], self.Pin[5], 200_000, 5_000)
        return self.panel.clocked(freq, timeout)


class NoticeMachine(Machine):
    """A Pico whose gated I2C0 on GP4 and GP5 carries the notice profile's panel."""

    def __init__(self, clock: Callable[[], int] = lambda: 0) -> None:
        super().__init__(clock)
        self.panel = Panel()

    def I2C(
        self,
        bus: int,
        /,
        *,
        sda: PinPort,
        scl: PinPort,
        freq: int,
        timeout: int = DEFAULT_I2C_TIMEOUT_US,
    ) -> Panel:
        assert (bus, sda, scl, freq) == (0, self.Pin[4], self.Pin[5], 400_000)
        return self.panel.clocked(freq, timeout)


def shtc3_word(value: int) -> bytes:
    """One SHTC3 data word with its CRC-8 (polynomial 0x31, initial 0xFF)."""
    crc = 0xFF
    for byte in value.to_bytes(2, "big"):
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return value.to_bytes(2, "big") + bytes([crc])


class SHTC3Sensor:
    """Script an SHTC3 at 0x70: wake, one normal-mode measurement, sleep, a NACK or a bad CRC."""

    WAKE = b"\x35\x17"
    MEASURE = b"\x78\x66"
    SLEEP = b"\xb0\x98"

    def __init__(self) -> None:
        # Raw words for the owner's bench reading of 22.1 Cel and 46 %RH (27 Nov).
        self.temperature_raw = 25_128
        self.humidity_raw = 30_147
        self.nack = False
        self.corrupt: set[str] = set()  # "temperature" and/or "humidity": send a wrong CRC.
        self.drop_measure = False  # Acknowledge the measurement command but never start it.
        self.awake = False
        self.ready = False
        self.commands: list[bytes] = []
        self.measurements = 0

    def writeto(self, data: bytes) -> int:
        if self.nack:
            raise OSError(5, "scripted SHTC3 NACK")
        command = bytes(data)
        self.commands.append(command)
        if command == self.WAKE:
            self.awake = True
            return 1
        if not self.awake:
            raise OSError(5, "a sleeping SHTC3 acknowledges only its wake-up command")
        if command == self.MEASURE:
            self.ready = not self.drop_measure
        else:
            assert command == self.SLEEP, command.hex()
            self.awake = False
        return 1

    def readfrom_into(self, data: bytearray) -> None:
        if self.nack or not self.ready:
            raise OSError(5, "scripted SHTC3 NACK")
        assert len(data) == 6
        self.ready = False
        self.measurements += 1
        frame = bytearray(shtc3_word(self.temperature_raw) + shtc3_word(self.humidity_raw))
        if "temperature" in self.corrupt:
            frame[2] ^= 0xFF
        if "humidity" in self.corrupt:
            frame[5] ^= 0xFF
        data[:] = frame


class SensorBus:
    """I2C0 on the later PicoBricks carrier, refusing any address outside its allowlist.

    The motor driver at 0x22 shares the real bus. Here any address other than the SHTC3 (and the
    status panel, when a test opts in) fails the test, and `addresses` keeps every one used.
    """

    def __init__(self, sensor: SHTC3Sensor, panel: Panel | None = None) -> None:
        self.sensor = sensor
        self.panel = panel
        self.addresses: list[int] = []

    @property
    def allowed(self) -> set[int]:
        return {0x70} if self.panel is None else {0x70, 0x3C}

    def _check(self, address: int) -> None:
        self.addresses.append(address)
        assert address in self.allowed, f"I2C address {address:#04x} is off the allowlist"

    def writeto(self, address: int, data: bytes | bytearray, /) -> int:
        self._check(address)
        if address == 0x70:
            return self.sensor.writeto(bytes(data))
        assert self.panel is not None
        return self.panel.writeto(address, data)

    def writevto(self, address: int, vector: list[bytes | memoryview], /) -> int:
        self._check(address)
        assert address == 0x3C and self.panel is not None
        return self.panel.writevto(address, vector)

    def readfrom_into(self, address: int, data: bytearray, /) -> None:
        self._check(address)
        assert address == 0x70
        self.sensor.readfrom_into(data)


class SensorMachine(Machine):
    """A Pico on the later PicoBricks carrier: pot, LDR and soil ADCs, and an SHTC3 on I2C0."""

    def __init__(self, clock: Callable[[], int] = lambda: 0, *, panel: bool = False) -> None:
        super().__init__(clock)
        self.sensor = SHTC3Sensor()
        self.panel = Panel() if panel else None
        self.bus = SensorBus(self.sensor, self.panel)
        self.frequencies: list[int] = []

    def I2C(
        self, bus: int, /, *, sda: PinPort, scl: PinPort, freq: int, timeout: int = 50_000
    ) -> SensorBus:
        assert (bus, sda, scl, timeout) == (0, self.Pin[4], self.Pin[5], 5_000)
        assert freq in ((100_000, 200_000) if self.panel is not None else (100_000,))
        self.frequencies.append(freq)
        if self.panel is not None:
            self.panel.clocked(freq, timeout)
        return self.bus
