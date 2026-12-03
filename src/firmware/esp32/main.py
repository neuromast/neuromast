"""Run the v0.5 node on the image's USB Serial/JTAG or UART0 console."""

import json
import os

from firmware.esp32.boards import LightBoard, RoomSensor, button_led, cyberbrick_core
from firmware.esp32.limits import ACTUATION, WATCHDOG_MS
from neuromast.node.core import Node

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.esp32._types import (
        USB,
        Build,
        Esp,
        Esp32,
        Input,
        Kept,
        Machine,
        Manifest,
        MicroPython,
        NeoPixels,
        Output,
        Select,
        Ticks,
        Watchdog,
    )


BUTTON_DEBOUNCE_MS = 30
HOLD_MS = 1_000
WIPE_MS = 10_000
READ_CHUNK = 64
REPL_WINDOW_MS = 3_000  # Scripted opportunity to interrupt boot before framed I/O.


class BoardClock:
    """Accumulate MicroPython tick differences between wraps."""

    def __init__(self, time: "Ticks") -> None:
        self._time = time
        self._raw = time.ticks_ms()
        self._ms = 0

    def __call__(self) -> int:
        raw = self._time.ticks_ms()
        self._ms += self._time.ticks_diff(raw, self._raw)
        self._raw = raw
        return self._ms


class FileStorage:
    """Stage persisted state before replacing it and boot acting profiles latched."""

    def __init__(self, path: str, acting: bool) -> None:
        self._path = path
        self._acting = acting

    def load(self) -> "Kept":
        """Load state, treating a missing file as the first boot."""
        try:
            with open(self._path) as source:
                kept: Kept = json.load(source)
        except OSError as error:
            if error.args[:1] != (2,):
                raise
            kept = {}
        if self._acting and ACTUATION not in kept.get("latched", ()):
            kept.setdefault("latched", []).append(ACTUATION)
        return kept

    def save(self, kept: "Kept") -> None:
        """Commit a complete file before replacing the previous state."""
        temporary = self._path + ".tmp"
        with open(temporary, "w") as target:
            json.dump(kept, target)
        os.rename(temporary, self._path)


class Firmware:
    """Service local controls, bounded serial input, deadlines and reports."""

    def __init__(
        self,
        node: Node,
        board: "LightBoard | RoomSensor",
        clock: "Callable[[], int]",
        source: "Input",
        sink: "Output",
        ready: "Callable[[], bool]",
        *,
        periods: "dict[int, list[str]] | None" = None,
        watchdog: "Watchdog | None" = None,
    ) -> None:
        self.node = node
        self._board = board
        self._clock = clock
        self._source = source
        self._sink = sink
        self._ready = ready
        self._watchdog = watchdog
        self._periods = periods or {}
        self._changed_ms = clock()
        self._next_report = {period: self._changed_ms + period for period in self._periods}
        self._button = self._stable = board.button_pressed()
        self._pressed_at: int | None = None
        self._stop_press = False
        self._latched = ACTUATION in node.latched

    def _gesture(self, light: LightBoard | None) -> list[bytes]:
        if self.node.s is None:
            self.node.open_window()
        elif light is not None:
            if ACTUATION in self.node.latched:
                if light.reset_stop():
                    return self.node.local_stop(ACTUATION, False)
            else:
                light.confirm()
        return []

    def _local(self, now: int) -> list[bytes]:
        pressed = self._board.button_pressed()
        light = self._board if isinstance(self._board, LightBoard) else None
        lines: list[bytes] = []
        if light is not None:
            if light.cyberbrick and pressed and light.active:
                self._stop_press = True
                self._pressed_at = None
                light.trip()
            elif not light.stop_closed() and not light.tripped:
                light.trip()
            if light.tripped and ACTUATION not in self.node.latched:
                lines = self.node.local_stop(ACTUATION, True)
            latched = ACTUATION in self.node.latched
            if latched and not self._latched:
                self._pressed_at = None
                self._stop_press = pressed
            self._latched = latched
        if pressed != self._button:
            self._button = pressed
            self._changed_ms = now
        if now - self._changed_ms < BUTTON_DEBOUNCE_MS:
            return lines
        if pressed == self._stable:
            if not pressed:
                self._stop_press = False
            return lines
        self._stable = pressed
        if pressed:
            # Keep an active-pulse stop press from doubling as a reset on release.
            if not self._stop_press and (
                light is None or self.node.s is None or light.stop_closed()
            ):
                self._pressed_at = now
            return lines
        started = self._pressed_at
        self._pressed_at = None
        self._stop_press = False
        if started is None:
            return lines
        elapsed = now - started
        if elapsed >= WIPE_MS and (light is None or ACTUATION in self.node.latched):
            self.node.wipe()
        elif (
            light is not None and light.cyberbrick and self.node.s is not None and elapsed < HOLD_MS
        ):
            light.trip()
            if ACTUATION not in self.node.latched:
                lines.extend(self.node.local_stop(ACTUATION, True))
        elif elapsed < WIPE_MS:
            lines.extend(self._gesture(light))
        return lines

    def _receive(self) -> bytes:
        data = bytearray()
        for _ in range(READ_CHUNK):
            if not self._ready():
                break
            byte = self._source.read(1)
            if not byte:
                break
            data.extend(byte)
            if byte == b"\n":
                break
        return bytes(data)

    def _send(self, lines: list[bytes]) -> None:
        for line in lines:
            while line:
                count = self._sink.write(line)
                if not count:
                    break
                line = line[count:]

    def step(self) -> None:
        """Complete one iteration before feeding the hardware watchdog."""
        now = self._clock()
        lines = self._local(now)
        lines.extend(self.node.poll())
        data = self._receive()
        if data:
            lines.extend(self.node.feed(data))
            if isinstance(self._board, LightBoard):
                for record in self.node.table:
                    if record["state"] == "running":
                        self._board.apply(record["end"])
        if self.node.session is not None:
            for period, refs in self._periods.items():
                if now >= self._next_report[period]:
                    self._next_report[period] = now + period
                    lines.extend(self.node.report(refs))
        self._send(lines)
        if self._watchdog is not None:
            self._watchdog.feed()


def run(root: str = "") -> None:
    """Boot the selected profile and bind to the image's binary console streams."""
    machine: Machine = __import__("machine")
    time: Ticks = __import__("time")
    select: Select = __import__("select")
    console: USB = __import__("sys")
    micropython: MicroPython = __import__("micropython")
    esp: Esp = __import__("esp")
    esp.osdebug(None)
    with open(root + "/esp32-build.json") as source:
        build: Build = json.load(source)
    clock = BoardClock(time)
    profile = build["board"]
    if profile == "c3-button-led":
        board = button_led(machine, clock)
    elif profile == "cyberbrick-core":
        neopixel: NeoPixels = __import__("neopixel")
        board = cyberbrick_core(machine, clock, neopixel)
    elif profile == "room-sensor":
        esp32: Esp32 = __import__("esp32")
        board = RoomSensor(machine, esp32)
    else:
        raise ValueError("unknown ESP32 profile")
    acting = isinstance(board, LightBoard)
    try:
        time.sleep_ms(REPL_WINDOW_MS)
    except KeyboardInterrupt:
        return
    with open(root + "/manifest.json", "rb") as source:
        manifest = source.read()
    described: Manifest = json.loads(manifest)
    periods: dict[int, list[str]] = {}
    for name, capability in described.get("properties", {}).items():
        period_ms = int(capability["nm:fresh"]["period_s"] * 1000)
        periods.setdefault(period_ms, []).append(name)
    storage = FileStorage(root + "/esp32-" + profile + "-state.json", acting)
    node = Node(manifest, build["fw"], board, clock, storage, os.urandom)
    poll = select.poll()
    poll.register(console.stdin, select.POLLIN)

    def ready() -> bool:
        return any(event & select.POLLIN for _, event in poll.poll(0))

    micropython.kbd_intr(-1)
    try:
        watchdog = machine.WDT(timeout=WATCHDOG_MS) if acting else None
        firmware = Firmware(
            node,
            board,
            clock,
            console.stdin.buffer,
            console.stdout.buffer,
            ready,
            periods=periods,
            watchdog=watchdog,
        )
        while True:
            firmware.step()
            time.sleep_ms(1)
    finally:
        if isinstance(board, LightBoard):
            board.trip()
        micropython.kbd_intr(3)


if __name__ == "__main__":
    run()
