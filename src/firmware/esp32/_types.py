"""Host-side types for the MicroPython bindings. This file stays off the board."""

from collections.abc import Callable
from typing import Protocol, TypedDict

Reading = tuple[int | float | bool | str | None, str | None]


class Pin(Protocol):
    def value(self, level: int, /) -> None: ...
    def __call__(self) -> int: ...
    def irq(self, *, handler: Callable[[object], None], trigger: int) -> object: ...


class PinFactory(Protocol):
    IN: int
    OUT: int
    PULL_UP: int
    IRQ_RISING: int

    def __call__(
        self, number: int, mode: int, pull: int | None = None, *, value: int = 0
    ) -> Pin: ...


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


class Machine(Protocol):
    @property
    def Pin(self) -> PinFactory: ...
    @property
    def Timer(self) -> TimerFactory: ...

    def WDT(self, *, timeout: int) -> Watchdog: ...


class Esp32(Protocol):
    def mcu_temperature(self) -> float: ...


class Esp(Protocol):
    def osdebug(self, destination: None, /) -> None: ...


class Pixel(Protocol):
    def __setitem__(self, index: int, rgb: tuple[int, int, int], /) -> None: ...
    def write(self) -> None: ...


class NeoPixels(Protocol):
    def NeoPixel(self, pin: Pin, count: int, /) -> Pixel: ...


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


class Fresh(TypedDict):
    period_s: float


Property = TypedDict("Property", {"nm:fresh": Fresh})


class Manifest(TypedDict, total=False):
    properties: dict[str, Property]
