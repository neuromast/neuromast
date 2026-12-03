"""Scripted Pico 2 W (RP2350) variant: wireless pins, RP2350-E9 handling, Pico H unchanged."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from firmware.pico import deploy, pico2w
from firmware.pico.bench import BenchLED
from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    LAMP_PIN,
    STOP_SENSE_PIN,
    EnviroPlus,
    NoticeOLED,
    PicoBricks,
    PicoBricksRead,
    PicoBricksSensors,
)
from firmware.pico.keypad import KeypadStatus
from firmware.pico.limits import LAMP_MAX_ON_MS
from firmware.pico.main import BUTTON_DEBOUNCE_MS, WIPE_MS
from firmware.pico.pico2w import RESERVED_PINS, ActiveLowStop, Pico2WMachine, ProbedButton
from firmware.pico.status import StatusDisplay
from neuromast.sim.port import Clock
from tests.firmware.fakes import (
    DHT,
    FRAMEBUF,
    KeypadMachine,
    Machine,
    NoticeMachine,
    Pad,
    PadMachine,
    Pins,
    ScreenMachine,
    SensorMachine,
    dht_module,
    module,
    pico_port,
)
from tests.support import SECRET, THING, Gateway

PICO_H_FILES = {
    "main.py",
    "manifest.json",
    "pico-build.json",
    "firmware/__init__.py",
    "firmware/pico/__init__.py",
    "firmware/pico/bench.py",
    "firmware/pico/boards.py",
    "firmware/pico/keypad.py",
    "firmware/pico/limits.py",
    "neuromast/__init__.py",
    "neuromast/node/__init__.py",
    "neuromast/node/core.py",
}
PAIR = {"v": "nm05", "thing": THING, "s": SECRET.hex()}


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def build(path: Path) -> dict[str, object]:
    return json.loads((path / "pico-build.json").read_text())


@pytest.mark.parametrize("profile", deploy.PROFILES)
def test_pico_h_bundles_are_unchanged_by_the_variant(profile: str, tmp_path: Path) -> None:
    default, explicit = tmp_path / "default", tmp_path / "explicit"
    deploy.build_bundle(default, profile)
    deploy.build_bundle(explicit, profile, board="pico")
    assert tree(default) == tree(explicit)
    assert set(tree(default)) == PICO_H_FILES
    assert "variant" not in build(default)
    assert (default / "main.py").read_bytes() == (deploy.FIRMWARE / "main.py").read_bytes()


@pytest.mark.parametrize("profile", deploy.PROFILES)
def test_pico2w_bundle_boots_the_adapter_over_the_same_profile(
    profile: str, tmp_path: Path
) -> None:
    pico, wireless = tmp_path / "pico", tmp_path / "pico2w"
    deploy.build_bundle(pico, profile)
    deploy.build_bundle(wireless, profile, board="pico2w")
    files = tree(wireless)
    assert set(files) == PICO_H_FILES | {"firmware/pico/main.py", "firmware/pico/pico2w.py"}
    assert files["main.py"] == (deploy.FIRMWARE / "pico2w_main.py").read_bytes()
    assert files["firmware/pico/main.py"] == tree(pico)["main.py"]
    assert files["manifest.json"] == tree(pico)["manifest.json"]
    for name in PICO_H_FILES - {"main.py", "pico-build.json"}:
        assert files[name] == tree(pico)[name]
    settings = build(wireless)
    assert settings["variant"] == "pico2w" and settings["board"] == profile
    assert settings["fw"] != build(pico)["fw"]
    with pytest.raises(ValueError, match="unknown board variant"):
        deploy.build_bundle(tmp_path / "other", profile, board="pico3")


@pytest.mark.parametrize("number", RESERVED_PINS)
def test_pico2w_build_refuses_a_wireless_pin(
    number: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def clashing(profile: str, relay: bool = False, **_: object) -> dict[int, str]:
        return {number: "onboard LED", BRICKS_BUTTON_PIN: "pairing button"}

    monkeypatch.setattr(deploy, "profile_pins", clashing)
    with pytest.raises(ValueError, match=rf"GP{number} \(onboard LED\) belongs to the Pico 2 W"):
        deploy.build_bundle(tmp_path / "refused", "bench-led", board="pico2w")
    assert not (tmp_path / "refused").exists()
    deploy.build_bundle(tmp_path / "pico", "bench-led")  # The Pico H keeps its own pin map.


def test_pico2w_accepts_every_real_profile_and_refuses_the_vsys_adc(tmp_path: Path) -> None:
    for profile in deploy.PROFILES:
        assert not set(deploy.profile_pins(profile, profile == "picobricks")) & set(RESERVED_PINS)
    for soil_pin in (26, 27, 28):
        out = tmp_path / f"soil-{soil_pin}"
        deploy.build_bundle(out, "picobricks-read-reduced", soil_pin=soil_pin, board="pico2w")
    deploy.build_bundle(tmp_path / "relay", "picobricks", True, board="pico2w")
    deploy.build_bundle(
        tmp_path / "screen", "picobricks-read-legacy", status_oled=True, board="pico2w"
    )
    with pytest.raises(ValueError, match="ADC pin"):
        deploy.build_bundle(tmp_path / "vsys", "picobricks-read-reduced", soil_pin=29)


@pytest.mark.parametrize(
    ("profile", "relay"), [*((p, False) for p in deploy.PROFILES), ("picobricks", True)]
)
def test_profile_pin_table_matches_what_each_board_claims(
    profile: str, relay: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    vendor: set[int] = set()

    def pimoroni(*, sda: int, scl: int) -> object:
        vendor.update((sda, scl))
        return object()

    def missing(*_: object, **__: object) -> object:
        raise OSError("scripted absent breakout")

    for name, fake in {
        "pimoroni_i2c": module("pimoroni_i2c", PimoroniI2C=pimoroni),
        "breakout_bme68x": module("breakout_bme68x", BreakoutBME68X=missing),
        "breakout_ltr559": module("breakout_ltr559", BreakoutLTR559=missing),
    }.items():
        monkeypatch.setitem(sys.modules, name, fake)
    clock = Clock()
    keypad = KeypadMachine()
    sensors = SensorMachine()
    notice = NoticeMachine()
    machine = (
        keypad
        if profile == "keypad-status-board"
        else sensors
        if profile == "picobricks-read-sensors"
        else notice
        if profile == "oled-notice"
        else Machine()
    )
    builders: dict[str, Callable[[], object]] = {
        "picobricks": lambda: PicoBricks(machine, clock, relay),
        "picobricks-read-legacy": lambda: PicoBricksRead(machine, clock, legacy=True),
        "picobricks-read-reduced": lambda: PicoBricksRead(machine, clock, legacy=False),
        "picobricks-read-sensors": lambda: PicoBricksSensors(sensors, clock, lambda _: None),
        "enviro-plus": lambda: EnviroPlus(machine, clock),
        "bench-led": lambda: BenchLED(machine, clock),
        "oled-notice": lambda: NoticeOLED(notice, clock, lambda _: None),
        "keypad-status-board": lambda: KeypadStatus(keypad, clock, lambda _: None),
    }
    builders[profile]()
    claimed = set(machine.Pin.by_number) | set(machine.adcs) | vendor
    assert claimed == set(deploy.profile_pins(profile, relay))


def test_status_screen_pins_are_in_the_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    screen = ScreenMachine()
    StatusDisplay(screen, Clock())
    plain = deploy.profile_pins("picobricks-read-reduced")
    with_screen = deploy.profile_pins("picobricks-read-reduced", status_oled=True)
    assert set(with_screen) - set(plain) == set(screen.Pin.by_number) == {4, 5}


def test_e9_holds_a_pico_h_stop_closed_after_it_opens() -> None:
    # Why the variant exists: the Pico H stop sense on an A2 pad with no external pull-down.
    stop = Pad()
    machine = PadMachine({STOP_SENSE_PIN: stop, BRICKS_BUTTON_PIN: Pad(external_pulldown=True)})
    board = BenchLED(machine, Clock())
    assert stop.pull == Pins.PULL_DOWN and not board.stop_closed()
    stop.wire(1)
    assert board.stop_closed()
    stop.wire(None)  # The contact opens; the leak holds the node high.
    assert board.stop_closed() and not board.stop_tripped


def test_pico2w_stop_is_active_low_and_reads_open_whenever_the_contact_is_open() -> None:
    stop = Pad()  # A2 stepping, no external parts: the worst case.
    machine = PadMachine({STOP_SENSE_PIN: stop, BRICKS_BUTTON_PIN: Pad(external_pulldown=True)})
    board = BenchLED(Pico2WMachine(machine), Clock())
    assert stop.pull == Pins.PULL_UP and not board.stop_closed()  # Unwired reads open.
    assert stop.rising is not None and stop.falling is None
    stop.wire(0)  # The closed contact switches GP16 to GND.
    assert board.stop_closed() and board.reset_stop()
    stop.wire(None)
    assert not board.stop_closed() and board.stop_tripped
    assert not board.reset_stop()


@pytest.mark.parametrize("a2", [True, False])
def test_either_mismatched_stop_harness_never_reads_closed(a2: bool) -> None:
    # A Pico H harness (contact to 3V3) on a Pico 2 W build.
    stop = Pad(a2=a2)
    pads = {STOP_SENSE_PIN: stop, BRICKS_BUTTON_PIN: Pad(a2=a2, external_pulldown=True)}
    board = BenchLED(Pico2WMachine(PadMachine(pads)), Clock())
    for contact in (1, None, 1, None):
        stop.wire(contact)
        assert not board.stop_closed() and not board.reset_stop()
    # A Pico 2 W harness (contact to GND) on a Pico H build.
    stop = Pad(a2=a2)
    pads = {STOP_SENSE_PIN: stop, BRICKS_BUTTON_PIN: Pad(a2=a2, external_pulldown=True)}
    board = BenchLED(PadMachine(pads), Clock())
    for contact in (0, None, 0, None):
        stop.wire(contact)
        assert not board.stop_closed() and not board.reset_stop()


def tap(gateway: Gateway, button: Pad) -> None:
    for contact in (1, None):
        button.wire(contact)
        gateway.poll()
        gateway.port.clock.ms += BUTTON_DEBOUNCE_MS
        gateway.poll()


def test_pico2w_stop_cuts_the_lamp_and_latches_until_a_local_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    stop, button = Pad(), Pad(external_pulldown=True)
    machine = PadMachine({STOP_SENSE_PIN: stop, BRICKS_BUTTON_PIN: button})
    adapter = Pico2WMachine(machine)
    clock = Clock()
    board = PicoBricks(adapter, clock, False)
    stop.wire(0)
    port = pico_port(board, clock, deploy.manifest_for("picobricks"), acting=True)
    assert adapter.Pin.button is not None and adapter.Pin.button.verified
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    lamp = machine.Pin[LAMP_PIN]
    assert gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS}, "pulse")["state"] == "running"
    assert lamp()
    stop.wire(None)  # The hard IRQ on the pull-up's rising edge cuts the lamp at once.
    assert not lamp() and board.stop_tripped
    stop.wire(0)
    gateway.poll()
    assert gateway.events[-1]["kind"] == "stop" and gateway.events[-1]["latched"]
    assert gateway.admit("lamp", "next")["reason"] == "stop_latched"
    tap(gateway, button)
    assert gateway.call("health", {})["latched"] == []
    assert gateway.write("lamp", {"for_ms": 50}, "after-reset")["state"] == "running"


def test_pico2w_button_without_an_external_pull_down_grants_nothing() -> None:
    button = Pad()  # A2 stepping, and the carrier has no pull-down of its own.
    machine = PadMachine({BRICKS_BUTTON_PIN: button})
    adapter = Pico2WMachine(machine)
    clock = Clock()
    board = PicoBricksRead(adapter, clock, legacy=False)
    port = pico_port(board, clock, deploy.manifest_for("picobricks-read-reduced"), acting=False)
    probe = adapter.Pin.button
    assert probe is not None and probe.failed and not probe.verified
    assert button.pull == Pins.PULL_DOWN and button()  # The probe's pull-up left it latched.
    for contact in (1, None):
        button.wire(contact)
        port.read()
        clock.ms += BUTTON_DEBOUNCE_MS
        port.read()
    assert port.node.window == 0
    gateway = Gateway(port)
    assert gateway.ask(None, 0, "pair", PAIR)["error"]["data"]["field"] == "window"
    assert board.read("button") == (False, None)


def test_pico2w_button_held_at_boot_still_wipes_then_probes_on_release() -> None:
    button = Pad(external_pulldown=True)
    adapter = Pico2WMachine(PadMachine({BRICKS_BUTTON_PIN: button}))
    clock = Clock()
    board = PicoBricksRead(adapter, clock, legacy=False)
    button.wire(1)  # Held from power-on.
    port = pico_port(board, clock, deploy.manifest_for("picobricks-read-reduced"), acting=False)
    probe = adapter.Pin.button
    assert probe is not None and not probe.verified and not probe.failed
    gateway = Gateway(port)
    gateway.pair()
    port.reboot()
    assert port.node.s == SECRET.hex()
    clock.ms = WIPE_MS
    port.read()
    assert port.node.s is None
    button.wire(None)
    port.read()
    assert probe.verified and not probe.failed and board.read("button") == (False, None)
    clock.ms += BUTTON_DEBOUNCE_MS  # Let the release settle before a fresh press.
    port.read()
    for contact in (1, None):  # A verified button opens pairing on the wiped node.
        button.wire(contact)
        port.read()
        clock.ms += BUTTON_DEBOUNCE_MS
        port.read()
    assert gateway.ask(None, 0, "pair", PAIR)["result"]["thing"] == THING


def test_adapter_refuses_wireless_pins_and_internal_pull_downs() -> None:
    machine = KeypadMachine()
    adapter = Pico2WMachine(machine)
    pin = adapter.Pin
    for number in RESERVED_PINS:
        for mode, pull in ((pin.IN, None), (pin.OUT, None), (pin.IN, pin.PULL_UP)):
            with pytest.raises(ValueError, match=f"GP{number} belongs to the Pico 2 W"):
                pin(number, mode, pull)
    with pytest.raises(ValueError, match="GP29 is the Pico 2 W wireless clock"):
        adapter.ADC(29)
    assert adapter.ADC(26) is machine.adcs[26]
    with pytest.raises(ValueError, match="GP12: no internal pull-down"):
        pin(12, pin.IN, pin.PULL_DOWN)
    with pytest.raises(ValueError, match="GP16: no internal pull-down"):
        pin(STOP_SENSE_PIN, pin.OUT, pin.PULL_DOWN)
    assert pin(15, pin.OUT, value=0) is machine.Pin[15] and 15 in machine.Pin.outputs
    stop = pin(STOP_SENSE_PIN, pin.IN, pin.PULL_DOWN)
    button = pin(BRICKS_BUTTON_PIN, pin.IN, pin.PULL_DOWN)
    assert isinstance(stop, ActiveLowStop) and isinstance(button, ProbedButton)
    assert pin(BRICKS_BUTTON_PIN, pin.IN, pin.PULL_DOWN) is button
    with pytest.raises(ValueError, match="input"):
        stop.value(1)
    with pytest.raises(ValueError, match="only reports its contact opening"):
        stop.irq(handler=print, trigger=pin.IRQ_RISING, hard=True)
    with pytest.raises(ValueError, match="input"):
        button.value(1)
    with pytest.raises(ValueError, match="polled"):
        button.irq(handler=print, trigger=pin.IRQ_FALLING, hard=True)
    sda, scl = pin(4, pin.IN), pin(5, pin.IN)
    assert adapter.I2C(0, sda=sda, scl=scl, freq=400_000, timeout=5_000) is machine.keys
    plain = Pico2WMachine(Machine())
    assert plain.I2C(0, sda=sda, scl=scl, freq=400_000) == (0, sda, scl, 400_000)
    sck, mosi = pin(18, pin.IN), pin(19, pin.IN)
    assert adapter.SPI(0, baudrate=1_000_000, sck=sck, mosi=mosi, miso=None) is machine.lights
    assert adapter.WDT(timeout=100) is machine.watchdog and adapter.Timer is machine.Timer
    adapter.enable_irq(adapter.disable_irq())


def test_boot_refuses_any_image_but_the_pico_2_w(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    monkeypatch.setattr(pico2w.shared, "run", started.append)
    for name in ("Raspberry Pi Pico with RP2040", "Raspberry Pi Pico 2 with RP2350", "arm64"):
        monkeypatch.setattr(pico2w.os, "uname", lambda name=name: SimpleNamespace(machine=name))
        with pytest.raises(RuntimeError, match="this bundle is for a Pico 2 W"):
            pico2w.boot(str(tmp_path))
    assert started == []


def test_pico2w_build_refuses_the_internal_soil_pull_down(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="RP2350-E9"):
        deploy.build_bundle(
            tmp_path / "pull", "picobricks-read-sensors", soil_pull_down=True, board="pico2w"
        )
