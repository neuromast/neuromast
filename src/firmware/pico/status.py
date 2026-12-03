"""A device-owned status screen on the PicoBricks OLED, drawn only from the node's local state.

Nothing on the wire reaches it: the manifest exports no display, `drive` never sees it, and each
loop pass runs the node's local checks and serial work before the screen gets one bounded unit
of work. It is advisory, never a safety indicator. Scripted; never run on a panel.
"""

import json

from firmware.pico.boards import (
    OLED_ADDRESS,
    OLED_COLUMNS,
    OLED_INIT,
    OLED_PAGE_RANGE,
    OLED_SCL_PIN,
    OLED_SDA_PIN,
)
from neuromast.node.core import PERIOD_MS

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import Framebuf, StatusBus, StatusMachine
    from firmware.pico.boards import PicoBricksRead
    from neuromast.node.core import Node


# Robotistan's V1 code runs this bus at 200 kHz; V2 leaves MicroPython's default.
STATUS_FREQ = 200_000
STATUS_TIMEOUT_US = 5_000  # A held bus fails one write fast instead of stalling the loop.
STATUS_REFRESH_MS = 1_000  # At most one new frame a second.
STATUS_RETRY_MS = 30_000  # A missing or failed panel is tried again this often.
STATUS_CHUNK = 32  # Data bytes per bus write: one write of at most 33 bytes per loop pass.
WIDTH = 128
ROWS = 8
COLUMNS = 16
SPINNER = "-\\|/"
INIT = OLED_INIT  # One command stream; see boards.py.
LABELS = {
    "soil_raw": "soil",
    "light_raw": "lght",
    "temperature": "temp",
    "humidity": "hum",
    "button": "btn",
}
REFUSED = b'"message":"refused"'
REASON = b'"reason":"'
REASON_CHARS = "abcdefghijklmnopqrstuvwxyz_"


def uptime(ms: int) -> str:
    """Hours, minutes and seconds since boot, or whole hours past 99."""
    seconds = ms // 1000
    hours = seconds // 3600
    if hours > 99:
        return f"{hours}h"
    return f"{hours}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def refusal(line: bytes) -> str | None:
    """The reason of a refusal the node sent, read from its own outgoing line."""
    if line.find(REFUSED) < 0:
        return None
    start = line.find(REASON)
    if start < 0:
        return None
    start += len(REASON)
    end = line.find(b'"', start)
    if end <= start:
        return None
    reason = line[start:end].decode()
    for char in reason:
        if char not in REASON_CHARS:
            return None
    return reason


class StatusDisplay:
    """Paint pairing, session, facts, stops and the last refusal, one short bus write at a time."""

    BOOT = ("NEUROMAST", "booting", "", "Ctrl-C now for", "the REPL (3 s)")
    REPL = ("NEUROMAST", "stopped for REPL", "", "status is off")
    HALT = ("NEUROMAST", "loop stopped", "", "no live status", "reset the board")

    def __init__(self, machine: "StatusMachine", clock: "Callable[[], int]") -> None:
        pin = machine.Pin
        self._bus: StatusBus = machine.I2C(
            0,
            sda=pin(OLED_SDA_PIN, pin.IN),
            scl=pin(OLED_SCL_PIN, pin.IN),
            freq=STATUS_FREQ,
            timeout=STATUS_TIMEOUT_US,
        )
        framebuf: Framebuf = __import__("framebuf")
        self._page = bytearray(WIDTH)
        self._view = memoryview(self._page)
        self._canvas = framebuf.FrameBuffer(self._page, WIDTH, 8, framebuf.MONO_VLSB)
        self._window = bytearray((0x00, OLED_COLUMNS, 0, WIDTH - 1, OLED_PAGE_RANGE, 0, 0))
        self._data: list[bytes | memoryview] = [b"\x40", self._view]
        self._clock = clock
        self._node: Node | None = None
        self._board: PicoBricksRead | None = None
        self._facts: list[tuple[str, int, int]] = []
        self._shown: list[str | None] = [None] * ROWS
        self._want = [""] * ROWS
        self._row = -1
        self._offset = 0
        self._ready = False
        self._next_frame_ms = 0
        self._retry_ms = 0
        self._beat = 0
        self._off = False
        self.frames = 0
        self.writes = 0
        self.refusal = ""
        self.note: str | None = None

    def start(self, node: "Node", board: "PicoBricksRead") -> None:
        """Follow this node and board, with each fact's period and age limit from the manifest."""
        self._node = node
        self._board = board
        properties = json.loads(node.manifest)["properties"]
        # The node keeps the manifest's order; a MicroPython dict does not.
        self._facts = [
            (
                name,
                int(properties[name]["nm:fresh"]["period_s"] * 1000),
                int(properties[name]["nm:fresh"]["max_age_s"] * 1000),
            )
            for name in node.props
        ]

    def observe(self, lines: "list[bytes]") -> None:
        """Keep the reason of the latest refusal among the lines the node is about to send."""
        for line in lines:
            reason = refusal(line)
            if reason is not None:
                self.refusal = reason

    def tick(self, now: int) -> None:
        """Do at most one unit of display work: one sample, one frame or one bus write."""
        if self._off or (self.note is not None and now < self._retry_ms):
            return
        try:
            self._work(now)
        except OSError:
            self._fail(now, "status_oled:no_response")
        except Exception:
            # A display bug must never stop the node: switch the screen off for this boot.
            self._fail(now, "status_oled:error")
            self._off = True

    def show_now(self, lines: "tuple[str, ...]") -> None:
        """Paint a whole fixed frame at once, for boot and shutdown when no loop is running."""
        try:
            if not self._ready:
                self._init()
            self._want = [lines[row] if row < len(lines) else "" for row in range(ROWS)]
            self._shown = [None] * ROWS
            self._row = self._next_dirty(0)
            while self._row >= 0:
                self._push()
            self.note = None
        except OSError:
            self._fail(self._clock(), "status_oled:no_response")
        except Exception:
            # Called from the loop's `finally`: it must never raise past the console restore.
            self._fail(self._clock(), "status_oled:error")

    def frame(self, now: int) -> "list[str]":
        """The eight rows of at most sixteen characters that describe the node right now."""
        node = self._node
        assert node is not None
        self._beat = (self._beat + 1) % len(SPINNER)
        if node.s is not None:
            pairing = "PAIRED"
        elif node.window > node.t:
            pairing = f"PAIR OPEN {(node.window - node.t + 999) // 1000:3d}s"
        else:
            pairing = "UNPAIRED"
        if node.session is not None:
            session = "live"
        elif node.pending is not None:
            session = "pend"
        else:
            session = "none"
        rows = [f"{pairing:<15}{SPINNER[self._beat]}", f"ses {session:<4}{uptime(now):>8}"]
        if node.outs:
            if node.latched:
                rows.append("STOP LATCHED")
            elif node.t < PERIOD_MS:
                rows.append(f"INHIBIT {(PERIOD_MS - node.t + 999) // 1000:4d}s")
            else:
                rows.append("stop clear")
        room = ROWS - 1 - len(rows)
        facts = self._facts
        if len(facts) > room:
            facts = facts[: room - 1]
        for name, _, max_age_ms in facts:
            rows.append(self._fact(name, max_age_ms, now))
        if len(facts) < len(self._facts):
            rows.append(f"+{len(self._facts) - len(facts)} more")
        while len(rows) < ROWS - 1:
            rows.append("")
        rows.append("rf " + self.refusal if self.refusal else "no refusal")
        return [row[:COLUMNS] for row in rows]

    def _fact(self, name: str, max_age_ms: int, now: int) -> str:
        board = self._board
        assert board is not None
        label = LABELS.get(name, name[:4])
        seen = board.seen.get(name)
        if seen is None:
            return f"{label:<4} ----- UNKN"
        raw, why, at = seen
        if raw is None:
            shown = "-----"
        elif raw is True or raw is False:
            shown = "down" if raw else "up"
        else:
            shown = str(raw)
        if why == "open_circuit":
            state = "OPEN"
        elif why is not None:
            state = "UNKN"
        elif now - at > max_age_ms:
            state = "STALE"
        else:
            state = "FRESH"
        return f"{label:<4} {shown:>5} {state}"

    def _work(self, now: int) -> None:
        if not self._ready:
            self._init()
            self.note = None
            return
        if self._row >= 0:
            self._push()
            return
        if self._sample(now):
            return
        if now < self._next_frame_ms:
            return
        self._next_frame_ms = now + STATUS_REFRESH_MS
        self._want = self.frame(now)
        self.frames += 1
        self._row = self._next_dirty(0)

    def _sample(self, now: int) -> bool:
        """Read one fact that is due on its own period, through the board's own read path."""
        board = self._board
        assert board is not None
        for name, period_ms, _ in self._facts:
            seen = board.seen.get(name)
            if seen is None or now - seen[2] >= period_ms:
                board.read(name)
                return True
        return False

    def _init(self) -> None:
        self._ready = False
        self._row = -1
        self._shown = [None] * ROWS
        self.writes += 1
        self._bus.writeto(OLED_ADDRESS, INIT)
        self._ready = True

    def _next_dirty(self, start: int) -> int:
        for row in range(start, ROWS):
            if self._shown[row] != self._want[row]:
                self._offset = -1
                return row
        return -1

    def _push(self) -> None:
        """Send one page's address window, or one chunk of its pixels."""
        row = self._row
        self.writes += 1
        if self._offset < 0:
            self._canvas.fill(0)
            self._canvas.text(self._want[row], 0, 0)
            self._window[5] = self._window[6] = row
            self._bus.writeto(OLED_ADDRESS, self._window)
            self._offset = 0
            return
        end = self._offset + STATUS_CHUNK
        self._data[1] = self._view[self._offset : end]
        self._bus.writevto(OLED_ADDRESS, self._data)
        self._offset = end
        if end >= WIDTH:
            self._shown[row] = self._want[row]
            self._row = self._next_dirty(row + 1)

    def _fail(self, now: int, note: str) -> None:
        self._ready = False
        self._row = -1
        self.note = note
        self._retry_ms = now + STATUS_RETRY_MS
