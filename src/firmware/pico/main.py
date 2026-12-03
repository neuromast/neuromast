"""Run the C1 node over the Pico's USB CDC streams."""

import json
import os

from firmware.pico.bench import BenchLED
from firmware.pico.boards import (
    SOIL_PIN,
    EnviroPlus,
    LocallyConfirmed,
    NoticeOLED,
    PicoBricks,
    PicoBricksRead,
    PicoBricksSensors,
    StoppedOutputs,
)
from firmware.pico.keypad import KeypadStatus
from firmware.pico.limits import ACTUATION, WATCHDOG_MS
from neuromast.node.core import Node

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import (
        USB,
        Board,
        Build,
        Input,
        Kept,
        KeypadMachine,
        Manifest,
        MicroPython,
        Output,
        Select,
        SensorMachine,
        StatusMachine,
        Ticks,
    )
    from firmware.pico.status import StatusDisplay


BUTTON_DEBOUNCE_MS = 30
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
    """Replace persisted state atomically and boot acting profiles latched."""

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
    """Service local controls, deadlines, USB frames and periodic reports."""

    def __init__(
        self,
        node: Node,
        board: "Board",
        clock: "Callable[[], int]",
        source: "Input",
        sink: "Output",
        ready: "Callable[[], bool]",
        *,
        acting: bool = False,
        periods: "dict[int, list[str]] | None" = None,
        status: "StatusDisplay | None" = None,
    ) -> None:
        self.node = node
        self._board = board
        self._clock = clock
        self._source = source
        self._sink = sink
        self._ready = ready
        self._acting = acting
        self._periods = periods or {}
        self._status = status
        self._boot_ms = self._changed_ms = clock()
        self._next_report_ms = {period: self._boot_ms + period for period in self._periods}
        self._button = self._stable_button = board.button_pressed()
        self._wipe_pending = self._button

    def _send(self, lines: list[bytes]) -> None:
        for line in lines:
            while line:
                count = self._sink.write(line)
                if not count:
                    break
                line = line[count:]

    def _local(self, now: int) -> list[bytes]:
        lines: list[bytes] = []
        closed = self._board.stop_closed()
        pico = self._board if isinstance(self._board, StoppedOutputs) else None
        tripped = not closed or (pico is not None and pico.stop_tripped)
        if self._acting and tripped and ACTUATION not in self.node.latched:
            lines = self.node.local_stop(ACTUATION, True)
        pressed = self._board.button_pressed()
        if self._wipe_pending:
            if not pressed:
                self._wipe_pending = False
            elif now - self._boot_ms >= WIPE_MS:
                self.node.wipe()
                self._wipe_pending = False
        if pressed != self._button:
            self._button = pressed
            self._changed_ms = now
        if pressed == self._stable_button or now - self._changed_ms < BUTTON_DEBOUNCE_MS:
            return lines
        self._stable_button = pressed
        if pressed:
            if self.node.s is None:
                self.node.open_window()
            elif pico is not None and ACTUATION in self.node.latched:
                if pico.reset_stop():
                    lines.extend(self.node.local_stop(ACTUATION, False))
            elif isinstance(pico, LocallyConfirmed):
                pico.confirm_pulse()
        return lines

    def step(self) -> None:
        """Handle local work first, then at most one frame's worth of USB input."""
        if isinstance(self._board, KeypadStatus):
            self._board.scan()
        now = self._clock()
        lines = self._local(now)
        lines.extend(self.node.poll())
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
        if data:
            lines.extend(self.node.feed(bytes(data)))
            if isinstance(self._board, StoppedOutputs):
                for record in self.node.table:
                    if record["state"] == "running":
                        self._board.apply(record["ref"], record["end"])
        if self.node.session is not None:
            for period, refs in self._periods.items():
                if now >= self._next_report_ms[period]:
                    self._next_report_ms[period] = now + period
                    lines.extend(self.node.report(refs))
        status = self._status
        if status is not None:
            status.observe(lines)
        self._send(lines)
        # The local status screen comes last and yields any pass that carried USB input.
        if status is not None and not data:
            status.tick(now)


def run(root: str = "") -> None:
    """Boot the selected board profile with binary USB and an acting-loop watchdog."""
    machine: KeypadMachine = __import__("machine")
    time: Ticks = __import__("time")
    select: Select = __import__("select")
    usb: USB = __import__("sys")
    micropython: MicroPython = __import__("micropython")
    with open(root + "/pico-build.json") as source:
        build: Build = json.load(source)
    clock = BoardClock(time)
    profile = build["board"]
    acting = profile in ("picobricks", "bench-led", "oled-notice", "keypad-status-board")
    if profile == "picobricks":
        board: Board = PicoBricks(machine, clock, build["relay"])
    elif profile == "bench-led":
        board = BenchLED(machine, clock)
    elif profile == "oled-notice":
        display_machine: StatusMachine = __import__("machine")
        board = NoticeOLED(display_machine, clock, time.sleep_ms)
    elif profile == "keypad-status-board":
        board = KeypadStatus(machine, clock, time.sleep_ms)
    elif profile in ("picobricks-read-legacy", "picobricks-read-reduced"):
        board = PicoBricksRead(
            machine,
            clock,
            legacy=profile == "picobricks-read-legacy",
            soil_pin=build.get("soil_pin", SOIL_PIN),
            soil_open_max=build.get("soil_open_max", 0),
            soil_pull_down=build.get("soil_pull_down", False),
        )
    elif profile == "picobricks-read-sensors":
        sensor_machine: SensorMachine = __import__("machine")
        board = PicoBricksSensors(
            sensor_machine,
            clock,
            time.sleep_ms,
            soil_pin=build.get("soil_pin", SOIL_PIN),
            soil_open_max=build.get("soil_open_max", 0),
            soil_pull_down=build.get("soil_pull_down", False),
        )
    elif profile == "enviro-plus":
        board = EnviroPlus(machine, clock)
    else:
        raise ValueError("unknown Pico profile")
    status: StatusDisplay | None = None
    if build.get("status_oled") and isinstance(board, PicoBricksRead):
        from firmware.pico import status as screen  # Only status builds carry this file.

        bus_machine: StatusMachine = __import__("machine")
        status = screen.StatusDisplay(bus_machine, clock)
        status.show_now(status.BOOT)  # Also clears a previous image the panel kept through reset.
    try:
        time.sleep_ms(REPL_WINDOW_MS)
    except KeyboardInterrupt:
        if status is not None:
            status.show_now(status.REPL)
        return
    with open(root + "/manifest.json", "rb") as source:
        manifest = source.read()
    described: Manifest = json.loads(manifest)
    periods: dict[int, list[str]] = {}
    for name, capability in described.get("properties", {}).items():
        period_ms = int(capability["nm:fresh"]["period_s"] * 1000)
        periods.setdefault(period_ms, []).append(name)
    storage = FileStorage(root + "/pico-state.json", acting)
    node = Node(manifest, build["fw"], board, clock, storage, os.urandom)
    if status is not None and isinstance(board, PicoBricksRead):
        status.start(node, board)
    poll = select.poll()
    serial = usb.stdin.buffer
    poll.register(usb.stdin, select.POLLIN)

    def ready() -> bool:
        return any(event & select.POLLIN for _, event in poll.poll(0))

    firmware = Firmware(
        node,
        board,
        clock,
        serial,
        usb.stdout.buffer,
        ready,
        acting=acting,
        periods=periods,
        status=status,
    )
    watchdog = machine.WDT(timeout=WATCHDOG_MS) if acting else None
    micropython.kbd_intr(-1)
    try:
        while True:
            firmware.step()
            if watchdog is not None:
                watchdog.feed()
            time.sleep_ms(1)
    finally:
        for ref in node.outs:
            board.drive(ref, None)
        if status is not None:
            status.show_now(status.HALT)
        micropython.kbd_intr(3)


if __name__ == "__main__":
    run()
