"""Replay the serial vectors through the firmware and test the build's boot entry point."""

import json
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from firmware.pico import deploy, pico2w
from firmware.pico import main as firmware
from firmware.pico.boards import BRICKS_BUTTON_PIN, OLED_ENABLE_PIN, SOIL_PIN, STOP_SENSE_PIN
from firmware.pico.keypad import KEYPAD_ENABLE_PIN, KEYPAD_SELECT_PIN
from firmware.pico.limits import ACTUATION, WATCHDOG_MS
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.sim.port import Clock, Memory
from tests import test_serial_vectors
from tests.firmware.fakes import (
    DHT,
    FRAMEBUF,
    KeypadMachine,
    Machine,
    NoticeMachine,
    PicoPort,
    Pins,
    ScreenMachine,
    SensorMachine,
    USBWire,
    dht_module,
    module,
)
from tests.schemas import errors
from tests.support import Gateway


def test_firmware_replays_every_serial_vector(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_serial_vectors, "SimPort", PicoPort)
    test_serial_vectors.test_every_line()


def test_periodic_report_uses_the_confirmed_session() -> None:
    clock = Clock()
    port = PicoPort(clock, Memory(), bytes, periods={250: ["button"]})
    gateway = Gateway(port, at=0)
    gateway.pair()
    gateway.hello()
    gateway.call("health", {})
    assert port.read() == b""
    clock.ms = 250
    (frame,) = gateway.exchange(b"")
    assert gateway.keys is not None and frame.verifies(gateway.keys.d2g)
    assert frame.counter == 2
    report = json.loads(frame.body)
    assert report["method"] == "report"
    assert report["params"]["pack"] == [{"n": "button", "vb": False}]
    assert port.read() == b""


@pytest.mark.parametrize(
    ("profile", "relay", "actions"),
    [
        ("picobricks", False, {"lamp"}),
        ("picobricks", True, {"lamp", "relay"}),
        ("picobricks-read-legacy", False, set[str]()),
        ("picobricks-read-reduced", False, set[str]()),
        ("picobricks-read-sensors", False, set[str]()),
        ("enviro-plus", False, set[str]()),
        ("bench-led", False, {"lamp"}),
        ("oled-notice", False, {"oled"}),
    ],
)
def test_profile_manifests_validate(profile: str, relay: bool, actions: set[str]) -> None:
    manifest = json.loads(deploy.manifest_for(profile, relay))
    assert not errors(manifest, "manifest.schema.json")
    assert set(manifest.get("actions", {})) == actions


@pytest.mark.parametrize(
    "profile",
    [
        "picobricks-read-legacy",
        "picobricks-read-reduced",
        "picobricks-read-sensors",
        "enviro-plus",
        "bench-led",
    ],
)
def test_deploy_copies_core_and_only_prints_commands(
    profile: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle = tmp_path / "pico bundle"
    monkeypatch.setattr(sys, "argv", ["deploy", profile, str(bundle), "--port", "/dev/pico test"])
    deploy.main()
    lines = [shlex.split(line) for line in capsys.readouterr().out.splitlines()]
    assert [line[:3] for line in lines] == [["mpremote", "connect", "/dev/pico test"]] * 4
    assert lines[-2][3:] == ["cp", str(bundle / "main.py"), ":/main.py"]
    assert lines[-1][3:] == ["reset"]
    assert (bundle / "neuromast/node/core.py").read_bytes() == (
        deploy.SOURCE / "neuromast/node/core.py"
    ).read_bytes()
    other = tmp_path / "other"
    deploy.build_bundle(other, profile)
    assert (bundle / "pico-build.json").read_bytes() == (other / "pico-build.json").read_bytes()


def test_boot_probes_over_binary_usb_and_refreshes_watchdog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_profile_boot("picobricks", True, {15}, tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("profile", "acting", "outputs"),
    [
        ("bench-led", True, {15}),
        ("picobricks-read-legacy", False, set[int]()),
        ("picobricks-read-reduced", False, set[int]()),
        ("picobricks-read-sensors", False, set[int]()),
        ("oled-notice", True, {OLED_ENABLE_PIN}),
        ("keypad-status-board", True, {KEYPAD_ENABLE_PIN, KEYPAD_SELECT_PIN}),
    ],
)
def test_showcase_bundle_boots_with_expected_outputs(
    profile: str, acting: bool, outputs: set[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_profile_boot(profile, acting, outputs, tmp_path, monkeypatch)


@pytest.mark.parametrize("profile", ["picobricks-read-reduced", "picobricks-read-sensors"])
@pytest.mark.parametrize("pull_down", [False, True])
def test_plant_read_boot_sets_the_soil_pull_down_only_when_built_with_it(
    profile: str, pull_down: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pins = _assert_profile_boot(
        profile, False, set[int](), tmp_path, monkeypatch, soil_pull_down=pull_down
    )
    assert (SOIL_PIN in pins.pulls) is pull_down
    if pull_down:
        assert pins.pulls[SOIL_PIN] == pins.PULL_DOWN
        assert pins.log.index(("adc", SOIL_PIN)) < pins.log.index(("pin", SOIL_PIN))


@pytest.mark.parametrize(
    ("profile", "acting", "outputs"),
    [
        ("picobricks", True, {15}),
        ("bench-led", True, {15}),
        ("picobricks-read-legacy", False, set[int]()),
        ("picobricks-read-reduced", False, set[int]()),
        ("picobricks-read-sensors", False, set[int]()),
        ("oled-notice", True, {OLED_ENABLE_PIN}),
        ("keypad-status-board", True, {KEYPAD_ENABLE_PIN, KEYPAD_SELECT_PIN}),
    ],
)
def test_pico2w_bundle_boots_through_the_pin_adapter(
    profile: str, acting: bool, outputs: set[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_profile_boot(profile, acting, outputs, tmp_path, monkeypatch, board="pico2w")


def test_keypad_boot_can_return_to_repl_before_framing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_profile_boot(
        "keypad-status-board",
        True,
        {KEYPAD_ENABLE_PIN, KEYPAD_SELECT_PIN},
        tmp_path,
        monkeypatch,
        recover=True,
    )


def _assert_profile_boot(
    profile: str,
    acting: bool,
    outputs: set[int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    recover: bool = False,
    soil_pull_down: bool = False,
    board: str = "pico",
) -> Pins:
    bundle = tmp_path / "bundle"
    deploy.build_bundle(bundle, profile, soil_pull_down=soil_pull_down, board=board)
    keypad = KeypadMachine() if profile == "keypad-status-board" else None
    sensors = SensorMachine() if profile == "picobricks-read-sensors" else None
    notice = NoticeMachine() if profile == "oled-notice" else None
    machine = keypad or sensors or notice or Machine()
    wire = USBWire()
    wire.incoming = encode_frame(
        None, 0, b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}'
    )
    interrupts: list[int] = []
    stdin = module("stdin", buffer=wire)

    class LoopEnded(Exception):
        pass

    class Poll:
        def register(self, stream: object, events: int) -> None:
            assert stream is stdin and events == 1

        def poll(self, timeout: int) -> list[tuple[USBWire, int]]:
            assert not timeout
            return [(wire, 1)] if wire.ready() else []

    def advance(delay_ms: int) -> None:
        if delay_ms == firmware.REPL_WINDOW_MS:
            if recover:
                raise KeyboardInterrupt
            return
        assert delay_ms == 1
        raise LoopEnded

    def diff(now: int, then: int) -> int:
        return now - then

    stubs = {
        "machine": module(
            "machine",
            Pin=machine.Pin,
            Timer=machine.Timer,
            ADC=machine.ADC,
            WDT=machine.WDT,
            I2C=machine.I2C,
            **({"SPI": keypad.SPI} if keypad is not None else {}),
        ),
        "time": module("time", ticks_ms=lambda: 0, ticks_diff=diff, sleep_ms=advance),
        "sys": module("sys", stdin=stdin, stdout=module("stdout", buffer=wire)),
        "select": module("select", POLLIN=1, poll=Poll),
        "micropython": module("micropython", kbd_intr=interrupts.append),
    }
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    monkeypatch.setattr(firmware, "__import__", stubs.__getitem__, raising=False)

    def boot() -> None:
        if board == "pico":
            firmware.run(str(bundle))
            return
        image = SimpleNamespace(machine="Raspberry Pi Pico 2 W with RP2350")
        monkeypatch.setattr(pico2w.os, "uname", lambda: image)
        pico2w.boot(str(bundle))

    if recover:
        boot()
        assert interrupts == [] and not wire.outgoing and machine.watchdog is None
        assert not machine.Pin[KEYPAD_ENABLE_PIN]()
        assert not (bundle / "pico-state.json").exists()
        return machine.Pin
    with pytest.raises(LoopEnded):
        boot()
    result = json.loads(parse_frame(wire.outgoing).body)["result"]
    assert result["model"] == f"nm-{profile}@0.1.0" and not result["paired"]
    assert interrupts == [-1, 3]
    if acting:
        assert machine.watchdog is not None
        assert (machine.watchdog.timeout, machine.watchdog.feeds) == (WATCHDOG_MS, 1)
    else:
        assert machine.watchdog is None
    assert machine.Pin.outputs == outputs
    assert {n for n in machine.Pin.outputs if machine.Pin[n]()} == (
        {KEYPAD_SELECT_PIN} if keypad is not None else set()
    )
    assert json.loads((bundle / "pico-state.json").read_text())["latched"] == (
        [ACTUATION] if acting else []
    )
    if sensors is not None:
        # Boot opens I2C0 for the SHTC3 but sends nothing until the first read.
        assert sensors.frequencies == [100_000] and not sensors.bus.addresses
    if acting and board == "pico2w":
        assert machine.Pin[STOP_SENSE_PIN]()  # Pulled up: an unwired stop reads open.
    if board == "pico2w":
        assert not set(machine.Pin.by_number) & set(pico2w.RESERVED_PINS)
    return machine.Pin


def test_board_clock_accumulates_across_tick_wrap() -> None:
    class Ticks:
        raw = 1022

        def ticks_ms(self) -> int:
            return self.raw

        def ticks_diff(self, now: int, then: int, /) -> int:
            return (now - then + 512) % 1024 - 512

        def sleep_ms(self, delay_ms: int, /) -> None:
            self.raw = (self.raw + delay_ms) % 1024

    ticks = Ticks()
    clock = firmware.BoardClock(ticks)
    assert clock() == 0
    ticks.sleep_ms(3)
    assert clock() == 3
    ticks.sleep_ms(7)
    assert clock() == 10


def test_storage_keeps_pairing_and_forces_latch_after_reboot(tmp_path: Path) -> None:
    path = str(tmp_path / "state.json")
    storage = firmware.FileStorage(path, True)
    assert storage.load() == {"latched": [ACTUATION]}
    storage.save({"boot": 1, "s": "00" * 32, "latched": [ACTUATION]})
    storage.save({"boot": 2, "s": "00" * 32, "latched": []})
    assert firmware.FileStorage(path, True).load() == {
        "boot": 2,
        "s": "00" * 32,
        "latched": [ACTUATION],
    }


# The wipe clock starts only once the loop runs, after the scripted startup window.
FULL_HOLD_MS = firmware.REPL_WINDOW_MS + firmware.WIPE_MS


HOLDS = [
    pytest.param(firmware.WIPE_MS, False, id="10s-from-power-on-misses"),
    pytest.param(FULL_HOLD_MS - 1, False, id="one-ms-short-misses"),
    pytest.param(FULL_HOLD_MS, True, id="startup-plus-wipe-hold-wipes"),
]


@pytest.mark.parametrize(("released_after_ms", "wiped"), HOLDS)
def test_power_on_hold_wipes_only_after_startup_plus_wipe_hold(
    released_after_ms: int, wiped: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_power_on_hold(released_after_ms, wiped, False, tmp_path, monkeypatch)


@pytest.mark.parametrize(("released_after_ms", "wiped"), HOLDS)
def test_power_on_hold_keeps_its_boundaries_with_the_status_screen_on(
    released_after_ms: int, wiped: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_power_on_hold(released_after_ms, wiped, True, tmp_path, monkeypatch)


def _assert_power_on_hold(
    released_after_ms: int,
    wiped: bool,
    screen: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = tmp_path / "bundle"
    deploy.build_bundle(bundle, "picobricks-read-legacy", status_oled=screen)
    (bundle / "pico-state.json").write_text(json.dumps({"boot": 1, "s": "ab" * 32}))
    machine = ScreenMachine() if screen else Machine()
    wire = USBWire()
    stdin = module("stdin", buffer=wire)
    ticks = [0]
    end_ms = FULL_HOLD_MS + 1_000

    class LoopEnded(Exception):
        pass

    class Poll:
        def register(self, stream: object, events: int) -> None:
            assert stream is stdin and events == 1

        def poll(self, timeout: int) -> list[tuple[USBWire, int]]:
            return []

    def sleep(delay_ms: int) -> None:
        button = machine.Pin[BRICKS_BUTTON_PIN]
        if delay_ms == firmware.REPL_WINDOW_MS:
            assert ticks[0] == 0
            button.value(1)  # Pressed at power-on, before the startup window.
        ticks[0] += delay_ms
        # Every loop pass up to and including released_after_ms still sees the press.
        if ticks[0] > released_after_ms:
            button.value(0)
        if ticks[0] >= end_ms:
            raise LoopEnded

    def diff(now: int, then: int) -> int:
        return now - then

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
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    monkeypatch.setattr(firmware, "__import__", stubs.__getitem__, raising=False)
    with pytest.raises(LoopEnded):
        firmware.run(str(bundle))
    state = json.loads((bundle / "pico-state.json").read_text())
    assert (state["s"] is None) == wiped
    if isinstance(machine, ScreenMachine):
        assert machine.panel.text[:2] == ["NEUROMAST", "loop stopped"]
        assert machine.panel.inits == 1 and len(machine.panel.sizes) > 100
