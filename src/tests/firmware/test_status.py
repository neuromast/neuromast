"""The device-owned status screen on the PicoBricks OLED, against a scripted SSD1306.

Everything here is scripted: no panel, bus or board has run this code.
"""

import itertools
import json
import sys
from pathlib import Path

import pytest

from firmware.pico import deploy
from firmware.pico import main as firmware
from firmware.pico.boards import BRICKS_BUTTON_PIN, OLED_ADDRESS, SOIL_PIN, PicoBricksRead
from firmware.pico.deploy import manifest_for
from firmware.pico.status import (
    STATUS_CHUNK,
    STATUS_REFRESH_MS,
    STATUS_RETRY_MS,
    StatusDisplay,
    refusal,
    uptime,
)
from neuromast.contract.frame import encode_frame
from neuromast.node.core import Node
from neuromast.sim.plant import FW
from neuromast.sim.port import Clock, Memory
from tests.firmware.fakes import (
    DHT,
    FRAMEBUF,
    PicoPort,
    ScreenMachine,
    USBWire,
    dht_module,
    module,
)
from tests.support import THING, Gateway

OPEN_MAX = 128


class Rig:
    """A plant read node with the status screen on, stepped one millisecond at a time."""

    def __init__(self, *, legacy: bool = False, status: bool = True) -> None:
        self.clock = Clock()
        self.machine = ScreenMachine(self.clock)
        self.board = PicoBricksRead(self.machine, self.clock, legacy=legacy, soil_open_max=OPEN_MAX)
        self.status = StatusDisplay(self.machine, self.clock) if status else None
        profile = "picobricks-read-legacy" if legacy else "picobricks-read-reduced"
        self.port = PicoPort(
            self.clock,
            Memory(),
            bytes,
            board=self.board,
            manifest=manifest_for(profile),
            status=self.status,
            observed=self.board,
        )
        self.gateway = Gateway(self.port, at=0)
        self.panel = self.machine.panel
        self.soil = self.machine.adcs[SOIL_PIN]
        self.soil.raw = 24_718

    def run(self, ms: int) -> None:
        """Let the loop run with no USB input, one pass per millisecond."""
        for _ in range(ms):
            self.port.firmware.step()
            self.clock.ms += 1

    def press(self) -> None:
        button = self.machine.Pin[BRICKS_BUTTON_PIN]
        button.value(1)
        self.run(100)
        button.value(0)


@pytest.fixture(autouse=True)
def drivers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))


def test_frames_follow_pairing_session_facts_and_refusals() -> None:
    rig = Rig()
    rig.run(1_500)
    assert rig.panel.text == [
        "UNPAIRED       |",
        "ses none 0:00:01",
        "soil 24718 FRESH",
        "btn     up FRESH",
        "",
        "",
        "",
        "no refusal",
    ]
    rig.press()
    rig.run(1_500)
    assert rig.panel.text[0][:15] == "PAIR OPEN  59s "
    rig.gateway.pair()
    rig.run(1_100)
    assert rig.panel.text[0].startswith("PAIRED ") and rig.panel.text[1] == "ses none 0:00:04"
    rig.gateway.hello()
    rig.run(1_100)
    assert rig.panel.text[1] == "ses pend 0:00:05"
    rig.gateway.call("describe", {})
    rig.run(1_100)
    assert rig.panel.text[1] == "ses live 0:00:06"

    rig.soil.raw = 97  # Inside the open band: the screen keeps the raw count it classified.
    rig.run(2_100)
    assert rig.panel.text[2] == "soil    97 OPEN"
    rig.soil.raw = None  # The ADC read fails: no raw count to show.
    rig.run(2_100)
    assert rig.panel.text[2] == "soil ----- UNKN"
    rig.soil.raw = 30_001
    rig.run(2_100)
    assert rig.panel.text[2] == "soil 30001 FRESH"

    # A second pairing is refused on the wire; the screen shows the node's own reason.
    rig.gateway.ask(None, 0, "pair", {"v": "nm05", "thing": THING, "s": "00" * 32})
    rig.run(1_100)
    assert rig.panel.text[7] == "rf denied"
    assert rig.panel.addresses == {OLED_ADDRESS}


def test_legacy_frame_shows_every_fact_and_a_failed_dht(monkeypatch: pytest.MonkeyPatch) -> None:
    dht = DHT()
    monkeypatch.setitem(sys.modules, "dht", dht_module(dht))
    rig = Rig(legacy=True)
    rig.machine.adcs[27].raw = 51_200
    rig.run(1_500)
    assert rig.panel.text[2:7] == [
        "soil 24718 FRESH",
        "lght 51200 FRESH",
        "temp    22 FRESH",
        "hum     57 FRESH",
        "btn     up FRESH",
    ]
    dht.connected = False
    rig.run(2_100)
    assert rig.panel.text[4:6] == ["temp ----- UNKN", "hum  ----- UNKN"]


def test_a_value_not_reread_within_its_max_age_shows_stale() -> None:
    rig = Rig()
    rig.run(1_500)
    status = rig.status
    assert status is not None
    # A loop that stalls stops re-reading: the last count ages past nm:fresh max_age_s (4 s).
    seen = rig.board.seen["soil_raw"]
    assert status.frame(seen[2] + 4_000)[2] == "soil 24718 FRESH"
    assert status.frame(seen[2] + 4_001)[2] == "soil 24718 STALE"


def test_stop_latch_and_boot_inhibit_rows_for_a_profile_with_outputs() -> None:
    class ActingRead(PicoBricksRead):
        def drive(self, ref: str, args: dict[str, int | bool | str] | None) -> None:
            assert args is None

    clock = Clock()
    machine = ScreenMachine(clock)
    board = ActingRead(machine, clock, legacy=True)
    node = Node(manifest_for("picobricks"), FW, board, clock, Memory(), bytes)
    status = StatusDisplay(machine, clock)
    status.start(node, board)
    node.latched = ["actuation"]
    rows = status.frame(0)
    assert rows[2] == "STOP LATCHED"
    # Five facts no longer fit beside the stop row: three show, then a count of the rest.
    assert rows[3:7] == ["soil ----- UNKN", "lght ----- UNKN", "temp ----- UNKN", "+2 more"]
    node.latched = []
    clock.ms = 1_500
    node.poll()
    assert status.frame(1_500)[2] == "INHIBIT   59s"
    clock.ms = 60_000
    node.poll()
    assert status.frame(60_000)[2] == "stop clear"


def test_refresh_is_capped_and_the_heartbeat_moves_every_frame() -> None:
    rig = Rig()
    status = rig.status
    assert status is not None
    rig.run(1)
    frames: list[list[str]] = []
    for _ in range(10):
        before = status.frames
        rig.run(STATUS_REFRESH_MS)
        assert status.frames - before == 1
        frames.append(rig.panel.text)
    spinner = [frame[0][15] for frame in frames]
    assert all(a != b for a, b in itertools.pairwise(spinner))
    assert [frame[1][-4:] for frame in frames[:3]] == ["0:00", "0:01", "0:02"]
    # Between frames the panel holds still; a frozen node would hold every row still.
    count = status.frames
    while status.frames == count:
        rig.run(1)
    rig.run(50)  # The new frame's rows are all on the panel.
    held = rig.panel.text
    rig.run(STATUS_REFRESH_MS - 100)
    assert rig.panel.text == held and status.frames == count + 1


def test_each_loop_pass_does_local_work_first_and_at_most_one_short_bus_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig()
    events: list[str] = []
    pressed = rig.board.button_pressed

    def local() -> bool:
        events.append("local")
        return pressed()

    monkeypatch.setattr(rig.board, "button_pressed", local)
    panel = rig.panel
    panel.log = events
    probe = encode_frame(None, 0, b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}')
    for step in range(3_000):
        events.clear()
        if step % 250 == 0:  # Some passes carry a whole request line.
            rig.port.write(probe)
            rig.port.firmware.step()
            assert events == ["local"]
            rig.port.wire.outgoing = b""
        else:
            rig.port.firmware.step()
            assert events[0] == "local" and events.count("bus") <= 1
        rig.clock.ms += 1
    assert max(panel.sizes) == 1 + STATUS_CHUNK
    assert rig.status is not None and rig.status.frames >= 2


def test_power_on_wipe_timing_and_wire_bytes_are_the_same_with_the_screen_on() -> None:
    def session(status: bool) -> list[object]:
        rig = Rig(status=status)
        answers: list[object] = []
        rig.run(1_500)
        answers.append(rig.gateway.pair())
        rig.gateway.hello()
        for count in (24_000, 97, 25_000):
            rig.soil.raw = count
            answers.append(rig.gateway.call("read", {"refs": ["soil_raw", "button"]}))
            rig.run(700)
            answers.append(rig.gateway.call("health", {}))
        return answers

    assert session(True) == session(False)


@pytest.mark.parametrize("errno", [5, 19, 110])
def test_a_missing_or_failing_panel_never_stops_the_node(errno: int) -> None:
    rig = Rig()
    status = rig.status
    assert status is not None
    rig.panel.fault = errno
    status.show_now(status.BOOT)
    assert status.note == "status_oled:no_response"
    rig.run(1_500)
    assert rig.gateway.pair()["result"]["thing"] == THING
    rig.gateway.hello()
    rig.run(STATUS_RETRY_MS * 2)
    health = rig.gateway.call("health", {})
    assert health["faults"] == [] and health["inhibited"] == []
    # One attempt at boot, then one per retry period while the loop runs.
    assert rig.panel.attempts == 3
    rig.panel.fault = None
    rig.run(STATUS_RETRY_MS)
    assert status.note is None and rig.panel.text[0].startswith("PAIRED ")
    assert rig.panel.text[2] == "soil 24718 FRESH"

    # A failure part-way through a frame resets the panel and repaints all of it next time.
    started = len(rig.panel.sizes)
    while len(rig.panel.sizes) == started:
        rig.run(1)
    rig.panel.fault = errno
    rig.run(20)
    assert status.note == "status_oled:no_response"
    rig.panel.fault = None
    inits = rig.panel.inits
    rig.run(STATUS_RETRY_MS + 100)
    assert rig.panel.inits == inits + 1 and rig.panel.text[7] == "no refusal"


def test_a_display_bug_switches_the_screen_off_and_the_node_carries_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig()
    status = rig.status
    assert status is not None

    def broken(now: int) -> list[str]:
        raise ZeroDivisionError(now)

    monkeypatch.setattr(status, "frame", broken)
    rig.run(1_500)
    assert status.note == "status_oled:error"
    writes = rig.panel.attempts
    rig.run(STATUS_RETRY_MS * 2)
    assert rig.panel.attempts == writes
    assert rig.gateway.pair()["result"]["thing"] == THING


def test_refusal_reasons_come_only_from_the_nodes_own_refusals() -> None:
    error = b'1\t-\t{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"refused",'
    assert refusal(error + b'"data":{"reason":"over_budget","retry":"after"}}}\n') == "over_budget"
    assert refusal(b'0\t-\t{"jsonrpc":"2.0","id":1,"result":{"reason":"denied"}}\n') is None
    assert refusal(error + b'"data":{}}}\n') is None
    assert refusal(error + b'"data":{"reason":"Bad!"}}}\n') is None
    assert refusal(error + b'"data":{"reason":"denied') is None
    assert refusal(error + b'"data":{"reason":""}}}\n') is None


def test_uptime_reads_as_a_clock_then_whole_hours() -> None:
    assert [uptime(ms) for ms in (0, 59_999, 3_599_000, 359_999_000, 360_000_000)] == [
        "0:00:00",
        "0:00:59",
        "0:59:59",
        "99:59:59",
        "100h",
    ]


def test_the_flag_is_for_plant_reads_only_and_leaves_the_manifest_alone(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="status-oled"):
        deploy.build_bundle(tmp_path / "bench", "bench-led", status_oled=True)
    plain, screen = tmp_path / "plain", tmp_path / "screen"
    deploy.build_bundle(plain, "picobricks-read-reduced")
    deploy.build_bundle(screen, "picobricks-read-reduced", status_oled=True)
    assert (plain / "manifest.json").read_bytes() == (screen / "manifest.json").read_bytes()
    assert "actions" not in json.loads((screen / "manifest.json").read_bytes())
    assert not (plain / "firmware/pico/status.py").exists()
    assert (screen / "firmware/pico/status.py").exists()
    assert "status_oled" not in json.loads((plain / "pico-build.json").read_text())
    build = json.loads((screen / "pico-build.json").read_text())
    assert build["status_oled"] is True
    assert build["fw"] != json.loads((plain / "pico-build.json").read_text())["fw"]


@pytest.mark.parametrize("recover", [False, True])
def test_boot_paints_over_the_old_image_and_the_halt_frame_marks_a_stopped_loop(
    recover: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    deploy.build_bundle(bundle, "picobricks-read-reduced", status_oled=True)
    machine = ScreenMachine()
    machine.panel.pages[0][0] = ord("P")  # The stock firmware's last image, kept through reset.
    wire = USBWire()
    stdin = module("stdin", buffer=wire)
    seen: list[list[str]] = []

    class LoopEnded(Exception):
        pass

    class Poll:
        def register(self, stream: object, events: int) -> None:
            assert stream is stdin and events == 1

        def poll(self, timeout: int) -> list[tuple[USBWire, int]]:
            return []

    ticks = [0]

    def diff(now: int, then: int) -> int:
        return now - then

    def sleep(delay_ms: int) -> None:
        if delay_ms == firmware.REPL_WINDOW_MS:
            seen.append(machine.panel.text)
            if recover:
                raise KeyboardInterrupt
        ticks[0] += delay_ms
        if ticks[0] >= firmware.REPL_WINDOW_MS + 3_000:
            seen.append(machine.panel.text)
            raise LoopEnded

    stubs = {
        "machine": module(
            "machine",
            Pin=machine.Pin,
            Timer=machine.Timer,
            ADC=machine.ADC,
            WDT=machine.WDT,
            I2C=machine.I2C,
        ),
        "time": module("time", ticks_ms=lambda: ticks[0], ticks_diff=diff, sleep_ms=sleep),
        "sys": module("sys", stdin=stdin, stdout=module("stdout", buffer=wire)),
        "select": module("select", POLLIN=1, poll=Poll),
        "micropython": module("micropython", kbd_intr=list[int]().append),
    }
    monkeypatch.setattr(firmware, "__import__", stubs.__getitem__, raising=False)
    if recover:
        firmware.run(str(bundle))
        assert seen[0][:2] == ["NEUROMAST", "booting"]
        assert machine.panel.text[:2] == ["NEUROMAST", "stopped for REPL"]
        return
    with pytest.raises(LoopEnded):
        firmware.run(str(bundle))
    assert seen[0][:2] == ["NEUROMAST", "booting"]
    assert seen[1][0].startswith("UNPAIRED") and seen[1][2].startswith("soil")
    assert machine.panel.text[:2] == ["NEUROMAST", "loop stopped"]
    assert machine.watchdog is None and not machine.Pin.outputs


def test_the_halt_frame_never_raises_past_the_console_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig()
    status = rig.status
    assert status is not None

    def wedged(address: int, data: bytes | bytearray, /) -> int:
        raise RuntimeError(address)

    monkeypatch.setattr(rig.panel, "writeto", wedged)
    status.show_now(status.HALT)
    assert status.note == "status_oled:error"


SCREEN = Path(__file__).parents[2] / "examples/pico/soil-watch/screen.txt"


def unplugged_screen() -> str:
    """The scripted frame the docs show: paired, live, probe unplugged, one refused pairing."""
    rig = Rig()
    rig.run(1_500)
    rig.gateway.pair()
    rig.gateway.hello()
    rig.gateway.call("describe", {})
    rig.soil.raw = 97
    rig.gateway.ask(None, 0, "pair", {"v": "nm05", "thing": THING, "s": "00" * 32})
    rig.run(219_000)
    return "\n".join(rig.panel.text) + "\n"


def test_the_documented_frame_is_the_one_the_firmware_paints() -> None:
    assert SCREEN.read_text() == unplugged_screen()
