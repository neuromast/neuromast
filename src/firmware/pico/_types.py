"""Host-side type checking for the Pico bindings. This file stays off the board."""

from collections.abc import Callable
from typing import NotRequired, Protocol, TypedDict

Reading = tuple[int | float | bool | str | None, str | None]


class Pin(Protocol):
    def value(self, level: int, /) -> None: ...
    def __call__(self) -> int: ...
    def irq(self, *, handler: Callable[[object], None], trigger: int, hard: bool) -> object: ...


class PinFactory(Protocol):
    IN: int
    OUT: int
    PULL_DOWN: int
    PULL_UP: int
    IRQ_FALLING: int
    IRQ_RISING: int

    def __call__(
        self, number: int, mode: int, pull: int | None = None, *, value: int = 0
    ) -> Pin: ...


class ADC(Protocol):
    def read_u16(self) -> int: ...


class Watchdog(Protocol):
    def feed(self) -> None: ...


class Timer(Protocol):
    def init(
        self, *, mode: int, period: int, callback: Callable[[object], None], hard: bool
    ) -> None: ...
    def deinit(self) -> None: ...


class TimerFactory(Protocol):
    ONE_SHOT: int

    def __call__(self, number: int, /) -> Timer: ...


class I2C(Protocol):
    def writeto_mem(self, address: int, register: int, data: bytes, /) -> None: ...
    def readfrom_mem_into(self, address: int, register: int, data: bytearray, /) -> None: ...


class SPI(Protocol):
    def write(self, data: bytes, /) -> None: ...


class Machine(Protocol):
    @property
    def Pin(self) -> PinFactory: ...
    @property
    def Timer(self) -> TimerFactory: ...

    def ADC(self, pin: int, /) -> ADC: ...
    def I2C(self, bus: int, /, *, sda: Pin, scl: Pin, freq: int) -> object: ...
    def WDT(self, *, timeout: int) -> Watchdog: ...
    def disable_irq(self) -> int: ...
    def enable_irq(self, state: int, /) -> None: ...


class KeypadMachine(Machine, Protocol):
    def I2C(self, bus: int, /, *, sda: Pin, scl: Pin, freq: int, timeout: int = 50_000) -> I2C: ...
    def SPI(self, bus: int, /, *, baudrate: int, sck: Pin, mosi: Pin, miso: None) -> SPI: ...


class DHT11(Protocol):
    def measure(self) -> None: ...
    def temperature(self) -> int: ...
    def humidity(self) -> int: ...


class DHTDriver(Protocol):
    def DHT11(self, pin: Pin, /) -> DHT11: ...


class PimoroniI2C(Protocol):
    def PimoroniI2C(self, *, sda: int, scl: int) -> object: ...


class BME(Protocol):
    def read(self) -> tuple[float, float, float, float, int, int, int]: ...


class BMEDriver(Protocol):
    def BreakoutBME68X(self, bus: object, /, *, address: int) -> BME: ...


class LTR(Protocol):
    LUX: int

    def get_reading(self) -> tuple[float, ...] | None: ...


class LTRDriver(Protocol):
    def BreakoutLTR559(self, bus: object, /) -> LTR: ...


class StatusBus(Protocol):
    def writeto(self, address: int, data: bytes | bytearray, /) -> object: ...
    def writevto(self, address: int, vector: list[bytes | memoryview], /) -> object: ...


class StatusMachine(Machine, Protocol):
    def I2C(
        self, bus: int, /, *, sda: Pin, scl: Pin, freq: int, timeout: int = 50_000
    ) -> StatusBus: ...


class SensorBus(Protocol):
    def writeto(self, address: int, data: bytes, /) -> object: ...
    def readfrom_into(self, address: int, data: bytearray, /) -> None: ...


class SensorMachine(Machine, Protocol):
    def I2C(
        self, bus: int, /, *, sda: Pin, scl: Pin, freq: int, timeout: int = 50_000
    ) -> SensorBus: ...


class FrameBuffer(Protocol):
    def fill(self, colour: int, /) -> None: ...
    def text(self, message: str, x: int, y: int, /) -> None: ...


class Framebuf(Protocol):
    MONO_VLSB: int

    def FrameBuffer(
        self, buffer: bytearray, width: int, height: int, format: int, /
    ) -> FrameBuffer: ...


class Board(Protocol):
    def read(self, name: str) -> Reading: ...
    def drive(self, ref: str, args: dict[str, int | bool | str] | None) -> None: ...
    def button_pressed(self) -> bool: ...
    def stop_closed(self) -> bool: ...


class Kept(TypedDict, total=False):
    boot: int
    s: str | None
    latched: list[str]


class Ticks(Protocol):
    def ticks_ms(self) -> int: ...
    def ticks_diff(self, now: int, then: int, /) -> int: ...
    def sleep_ms(self, delay_ms: int, /) -> None: ...


class Input(Protocol):
    def read(self, n: int, /) -> bytes | None: ...


class Output(Protocol):
    def write(self, data: bytes, /) -> int | None: ...


class Poll(Protocol):
    def register(self, stream: object, events: int, /) -> None: ...
    def poll(self, timeout: int, /) -> list[tuple[object, int]]: ...


class Select(Protocol):
    POLLIN: int

    def poll(self) -> Poll: ...


class USBInput(Protocol):
    buffer: Input


class USBOutput(Protocol):
    buffer: Output


class USB(Protocol):
    stdin: USBInput
    stdout: USBOutput


class MicroPython(Protocol):
    def kbd_intr(self, character: int, /) -> None: ...


class Build(TypedDict):
    board: str
    fw: str
    relay: bool
    soil_pin: NotRequired[int]
    soil_open_max: NotRequired[int]
    status_oled: NotRequired[bool]
    soil_pull_down: NotRequired[bool]


class Fresh(TypedDict):
    period_s: float


Property = TypedDict("Property", {"nm:fresh": Fresh})


class Manifest(TypedDict, total=False):
    properties: dict[str, Property]
