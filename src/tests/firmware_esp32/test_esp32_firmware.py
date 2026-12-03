"""Simulate the ESP32 boot entry point, pins, binary console and cutoff."""

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from examples.esp32.simulation import Cable, Device, Input, Machine, Output, Pixels, Temperature
from firmware.esp32 import deploy
from firmware.esp32 import main as firmware
from firmware.esp32.boards import (
    BOOT_BUTTON_PIN,
    CONTACT_PIN,
    CYBERBRICK_PIXEL_PIN,
    LAMP_PIN,
    PROFILES,
    STOP_PIN,
)
from firmware.esp32.limits import (
    ACTUATION,
    CONFIRM_MS,
    LAMP,
    LAMP_MAX_ON_MS,
    PIXEL_GREEN,
    WATCHDOG_MS,
)
from firmware.pico.limits import LAMP as PICO_LAMP
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.tags import auth_tag
from neuromast.sim.port import Clock
from tests.firmware.fakes import module
from tests.schemas import errors
from tests.support import AUTHORITY, THING, Gateway

ACTING = ("c3-button-led", "cyberbrick-core")
FW = "sha256:" + "0" * 64  # Public scripted identity for the bindings tests.


def device_for(profile: str) -> Device:
    return Device(profile, deploy.manifest_for(profile), FW)


def paired(profile: str) -> tuple[Device, Gateway]:
    device = device_for(profile)
    gateway = Gateway(device)  # type: ignore[arg-type]  # Same stream, node and clock as SimPort.
    gateway.pair()
    gateway.hello()
    gateway.call("health", {})
    return device, gateway


@pytest.mark.parametrize("profile", PROFILES)
def test_bundle_is_stable_and_cli_prints_without_running_tools(
    profile: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle = tmp_path / "esp32 bundle"
    port = "/dev/scripted port"
    monkeypatch.setattr(sys, "argv", ["deploy", profile, str(bundle), "--port", port])

    def forbid(*args: object, **kwargs: object) -> None:
        pytest.fail("deploy attempted to open a device or run a process")

    with monkeypatch.context() as isolated:
        isolated.setattr(os, "open", forbid)
        isolated.setattr(subprocess, "Popen", forbid)
        deploy.main()
    commands = [shlex.split(line) for line in capsys.readouterr().out.splitlines()]
    assert len(commands) == 4
    assert all(line[:3] == ["mpremote", "connect", port] for line in commands)
    assert commands[-2][3:] == ["fs", "cp", str(bundle / "main.py"), ":/main.py"]
    assert commands[-1][3:] == ["reset"]
    assert (bundle / "neuromast/node/core.py").read_bytes() == (
        deploy.SOURCE / "neuromast/node/core.py"
    ).read_bytes()
    assert not (bundle / "firmware/esp32/_types.py").exists()
    manifest = (bundle / "manifest.json").read_bytes()
    assert not errors(json.loads(manifest), "manifest.schema.json")
    actions = json.loads(manifest).get("actions", {})
    assert bool(actions) == (profile in ACTING)
    if actions:
        assert actions["lamp"]["nm:limits"] == LAMP == PICO_LAMP
    other = tmp_path / "same-profile"
    deploy.build_bundle(other, profile)
    assert (bundle / "esp32-build.json").read_bytes() == (other / "esp32-build.json").read_bytes()
    with pytest.raises(FileExistsError):
        deploy.build_bundle(bundle, profile)
    with pytest.raises(ValueError, match="unknown ESP32 profile"):
        deploy.build_bundle(tmp_path / "invalid", "missing")
    assert not (tmp_path / "invalid").exists()
    assert (bundle / "manifest.json").read_bytes() == manifest


@pytest.mark.parametrize(
    ("profile", "outputs", "recover"),
    [
        pytest.param("c3-button-led", {LAMP_PIN}, False, id="c3-button-led"),
        pytest.param("room-sensor", set[int](), False, id="room-sensor"),
        pytest.param("cyberbrick-core", {CYBERBRICK_PIXEL_PIN}, False, id="cyberbrick-core"),
        pytest.param("cyberbrick-core", {CYBERBRICK_PIXEL_PIN}, True, id="recovery-blanks-pixel"),
    ],
)
def test_bundle_boots_binary_console_safely(
    profile: str, outputs: set[int], recover: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bundle"
    deploy.build_bundle(root, profile)
    clock = Clock()
    machine, cable = Machine(clock), Cable()
    temp, pixels = Temperature(), Pixels()
    if profile == "cyberbrick-core":
        # An externally powered pixel can still hold this value during the MCU reset.
        pixels.rgb = (0, PIXEL_GREEN, 0)
    interrupt: list[int] = []
    logging: list[None] = []
    stdin = module("stdin", buffer=Input(cable))
    # The trailing bytes also force the input to take more than one bounded serial step.
    body = b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}'
    cable.incoming.extend(encode_frame(None, 0, body) + b" " * 200)

    class Poll:
        def register(self, stream: object, events: int) -> None:
            assert stream is stdin and events == 1

        def poll(self, timeout: int) -> list[tuple[object, int]]:
            assert timeout == 0
            return [(stdin, 1)] if cable.ready() else []

    class LoopEnded(Exception):
        pass

    def sleep(ms: int) -> None:
        if ms == firmware.REPL_WINDOW_MS:
            if recover:
                raise KeyboardInterrupt
            return
        assert ms == 1
        raise LoopEnded

    def diff(now: int, then: int) -> int:
        return now - then

    modules = {
        "machine": module("machine", Pin=machine.Pin, Timer=machine.Timer, WDT=machine.WDT),
        "esp32": module("esp32", mcu_temperature=temp.mcu_temperature),
        "esp": module("esp", osdebug=logging.append),
        "neopixel": module("neopixel", NeoPixel=pixels.NeoPixel),
        "time": module("time", ticks_ms=clock, ticks_diff=diff, sleep_ms=sleep),
        "sys": module("sys", stdin=stdin, stdout=module("stdout", buffer=Output(cable))),
        "select": module("select", POLLIN=1, poll=Poll),
        "micropython": module("micropython", kbd_intr=interrupt.append),
    }
    monkeypatch.setattr(firmware, "__import__", modules.__getitem__, raising=False)
    if recover:
        firmware.run(str(root))
        assert interrupt == [] and not cable.outgoing and machine.watchdog is None
        assert not list(root.glob("*-state.json")) and pixels.rgb == (0, 0, 0)
        return
    with pytest.raises(LoopEnded):
        firmware.run(str(root))
    probe = json.loads(parse_frame(bytes(cable.outgoing)).body)["result"]
    assert probe["model"] == f"nm-{profile}@0.1.0" and not probe["paired"]
    assert interrupt == [-1, 3] and logging == [None] and len(cable.incoming) == 200
    assert machine.Pin.outputs == outputs
    if profile == "cyberbrick-core":
        assert pixels.rgb == (0, 0, 0) and pixels.writes == [(0, 0, 0)]
    assert not any(machine.Pin.pins[n]() for n in outputs)
    state = json.loads((root / f"esp32-{profile}-state.json").read_bytes())
    assert state["latched"] == ([ACTUATION] if outputs else [])
    if outputs:
        watchdog = machine.watchdog
        assert watchdog is not None and (watchdog.timeout, watchdog.feeds) == (WATCHDOG_MS, 1)
    else:
        assert machine.watchdog is None


@pytest.mark.parametrize("profile", ACTING)
def test_acting_profile_requires_local_reset_confirmation_and_enforces_sheet(profile: str) -> None:
    device, gateway = paired(profile)
    gesture = firmware.HOLD_MS if profile == "cyberbrick-core" else firmware.BUTTON_DEBOUNCE_MS
    assert gateway.admit("lamp", "latched")["reason"] == "stop_latched"
    device.press(gesture)
    assert gateway.write("lamp", {"for_ms": 200}, "no-confirmation")["field"] == "owner_enable"
    device.press(gesture)
    refused = gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS + 1}, "overlong")
    assert (refused["reason"], refused["bound"]) == ("out_of_range", LAMP_MAX_ON_MS)
    assert not device.lit

    challenge = gateway.admit("lamp", "cap")
    args = {"for_ms": LAMP_MAX_ON_MS}
    params = {
        "ref": "lamp",
        "args": args,
        "cmd": "cap",
        "rev": challenge["rev"],
        "adm": {"nonce": challenge["nonce"], "end": challenge["end"]},
        "auth": auth_tag(
            AUTHORITY,
            THING,
            challenge["boot"],
            challenge["nonce"],
            challenge["end"],
            "cap",
            "lamp",
            challenge["rev"],
            args,
        ),
    }
    accepted = gateway.call("write", params)
    assert accepted["state"] == "running" and device.lit
    deadline = device.machine.Timer.deadline
    assert deadline == device.clock() + LAMP_MAX_ON_MS
    device.advance(40)
    assert gateway.call("write", params)["dup"]
    assert device.machine.Timer.deadline == deadline
    if profile == "cyberbrick-core":
        assert device.pixels.rgb == (0, PIXEL_GREEN, 0)
    device.advance(LAMP_MAX_ON_MS - 40)
    assert not device.lit
    assert gateway.call("read", {"cmd": "cap"})["state"] == "completed"
    assert gateway.write("lamp", {"for_ms": 200}, "spent-confirmation")["field"] == "owner_enable"


@pytest.mark.parametrize("profile", ACTING)
@pytest.mark.parametrize("loss", ["agent", "serial", "timer_scheduler"])
def test_pulse_ends_when_traffic_or_soft_callback_stops(profile: str, loss: str) -> None:
    device, gateway = paired(profile)
    gesture = firmware.HOLD_MS if profile == "cyberbrick-core" else firmware.BUTTON_DEBOUNCE_MS
    device.press(gesture)
    device.press(gesture)
    assert gateway.write("lamp", {"for_ms": 200}, "pulse")["state"] == "running"
    if loss == "serial":
        device.cable.connected = False
    assert device.lit
    device.clock.ms += 199
    device.loop.step()
    assert device.lit
    device.clock.ms += 1
    if loss == "timer_scheduler":
        device.loop.step()
    else:
        device.machine.Timer.dispatch()  # VM scheduler available, other work may be delayed.
    assert not device.lit


def test_c3_series_contact_opens_even_during_a_vm_stall_and_software_latches() -> None:
    device, gateway = paired("c3-button-led")
    device.press()
    device.press()
    assert gateway.write("lamp", {"for_ms": 400}, "pulse")["state"] == "running"
    assert device.lit
    sense = device.machine.Pin.pins[STOP_PIN]
    series_closed = True

    def light_has_power() -> bool:
        return device.lit and series_closed

    assert light_has_power()
    series_closed = False
    sense.value(1)
    assert not light_has_power() and device.lit  # No Python ran on the board.
    device.step()
    assert not device.lit
    sense.value(0)
    series_closed = True
    assert gateway.admit("lamp", "reclosed")["reason"] == "stop_latched"
    device.press()
    assert gateway.call("health", {})["latched"] == []
    assert not device.lit


def test_active_cyberbrick_stop_press_cannot_reset_its_own_latch() -> None:
    device, gateway = paired("cyberbrick-core")
    device.press(firmware.HOLD_MS)
    device.press(firmware.HOLD_MS)
    assert gateway.write("lamp", {"for_ms": 400}, "pulse")["state"] == "running"
    device.press(firmware.HOLD_MS)
    assert not device.lit and device.pixels.rgb == (0, 0, 0)
    assert gateway.admit("lamp", "same-press")["reason"] == "stop_latched"
    device.press(firmware.HOLD_MS)
    assert gateway.call("health", {})["latched"] == []


@pytest.mark.parametrize("profile", ACTING)
def test_stalled_vm_does_not_feel_timer_and_reboot_is_dark_and_latched(profile: str) -> None:
    device, gateway = paired(profile)
    gesture = firmware.HOLD_MS if profile == "cyberbrick-core" else firmware.BUTTON_DEBOUNCE_MS
    device.press(gesture)
    device.press(gesture)
    assert gateway.write("lamp", {"for_ms": 200}, "pulse")["state"] == "running"
    watchdog = device.machine.watchdog
    assert watchdog is not None and not watchdog.expired()
    device.clock.ms += WATCHDOG_MS  # No VM dispatch and no loop to feed the watchdog.
    assert watchdog.expired() and device.lit
    restarted = Device(profile, deploy.manifest_for(profile), FW, device.state)
    assert not restarted.lit and restarted.loop.node.latched == [ACTUATION]
    assert restarted.loop.node.boot != device.loop.node.boot


def test_failed_send_never_feeds_watchdog() -> None:
    device, gateway = paired("c3-button-led")
    device.press()
    device.press()
    assert gateway.write("lamp", {"for_ms": 200}, "pulse")["state"] == "running"
    watchdog = device.machine.watchdog
    assert watchdog is not None
    before = watchdog.feeds
    device.cable.fail_tx = True
    device.clock.ms += 200  # Node poll emits the completion before attempting the send.
    with pytest.raises(OSError, match="scripted transmit"):
        device.loop.step()
        pytest.fail("the failed send did not raise")
    assert not device.lit and watchdog.feeds == before


def test_room_facts_have_no_outputs_and_faults_are_explicit() -> None:
    device, gateway = paired("room-sensor")
    assert not device.machine.Pin.outputs and device.machine.watchdog is None
    switch = device.machine.Pin.pins[CONTACT_PIN]
    refs = ["temperature", "contact"]
    result = gateway.call("read", {"refs": refs})
    assert result["pack"] == [{"n": "temperature", "v": 34.5}, {"n": "contact", "vs": "open"}]
    assert gateway.admit("lamp", "read-only")["reason"] == "unsupported"
    switch.value(0)
    assert gateway.call("read", {"refs": ["contact"]})["pack"] == [{"n": "contact", "vs": "closed"}]
    switch.value(1)
    assert gateway.call("read", {"refs": ["contact"]})["pack"] == [{"n": "contact", "vs": "open"}]
    switch.read_fault = True
    device.temperature.value = float("nan")
    result = gateway.call("read", {"refs": refs})
    assert result["unknown"] == [
        {"n": "temperature", "why": "out_of_range"},
        {"n": "contact", "why": "no_response"},
    ]
    assert result["pack"] == []


def test_periodic_report_and_latch_on_boot(tmp_path: Path) -> None:
    state = firmware.FileStorage(str(tmp_path / "state.json"), acting=True)
    assert state.load() == {"latched": [ACTUATION]}
    state.save({"boot": 1, "latched": []})
    assert state.load() == {"boot": 1, "latched": [ACTUATION]}

    device = device_for("room-sensor")
    dispatch: Callable[[], bool] = device.cable.ready
    device.loop = firmware.Firmware(
        device.loop.node,
        device.board,
        device.clock,
        Input(device.cable),
        Output(device.cable),
        dispatch,
        periods={2_000: ["temperature", "contact"]},
    )
    device.press()
    assert device.loop.node.window > device.clock()
    gateway = Gateway(device)  # type: ignore[arg-type]
    gateway.pair()
    gateway.hello()
    gateway.call("health", {})
    device.clock.ms += 2_000
    report = parse_frame(device.read())
    assert gateway.keys is not None and report.verifies(gateway.keys.d2g)
    assert json.loads(report.body)["method"] == "report"


def test_unpaired_room_button_held_on_start_does_not_create_a_window() -> None:
    device = device_for("room-sensor")
    button = device.machine.Pin.pins[device.button]
    button.value(0)
    device.loop = firmware.Firmware(
        device.loop.node,
        device.board,
        device.clock,
        Input(device.cable),
        Output(device.cable),
        device.cable.ready,
    )
    device.advance(firmware.WIPE_MS)
    button.value(1)
    device.advance(firmware.BUTTON_DEBOUNCE_MS)
    body = b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}'
    device.write(encode_frame(None, 0, body))
    assert json.loads(parse_frame(device.read()).body)["result"]["window_ms"] == 0


def test_expired_confirmation_and_minute_budget_refuse_further_pulses() -> None:
    device, gateway = paired("c3-button-led")
    device.press()
    device.press()
    device.advance(CONFIRM_MS)
    assert gateway.write("lamp", {"for_ms": 200}, "expired")["field"] == "owner_enable"

    for index in range(LAMP["on_ms_per_min"] // LAMP_MAX_ON_MS):
        device.press()
        assert gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS}, f"pulse-{index}")["state"] == (
            "running"
        )
        device.advance(LAMP_MAX_ON_MS)
    device.press()
    refused = gateway.write("lamp", {"for_ms": 1}, "beyond-budget")
    assert refused["reason"] == "over_budget" and not device.lit


def test_hold_which_began_before_reclosing_stop_cannot_reset_latch() -> None:
    device, gateway = paired("c3-button-led")
    button = device.machine.Pin.pins[device.button]
    sense = device.machine.Pin.pins[STOP_PIN]
    sense.value(1)
    button.value(0)
    device.step()
    device.advance(firmware.BUTTON_DEBOUNCE_MS)
    sense.value(0)
    button.value(1)
    device.step()
    device.advance(firmware.BUTTON_DEBOUNCE_MS)
    assert gateway.admit("lamp", "held-too-soon")["reason"] == "stop_latched"
    device.press()
    assert gateway.call("health", {})["latched"] == []


def test_a_delayed_callback_cannot_end_a_new_pulse() -> None:
    device, gateway = paired("c3-button-led")
    device.press()
    device.press()
    assert gateway.write("lamp", {"for_ms": 200}, "before-stop")["state"] == "running"
    old_callback = device.machine.Timer.callback
    assert old_callback is not None
    sense = device.machine.Pin.pins[STOP_PIN]
    sense.value(1)
    device.step()
    sense.value(0)
    device.press()
    device.press()
    assert gateway.write("lamp", {"for_ms": 200}, "after-stop")["state"] == "running"
    old_callback(device.machine.Timer)
    assert device.lit
    device.advance(200)
    assert not device.lit


@pytest.mark.parametrize(
    ("pressed_at_ms", "hold_ms", "wiped"),
    [
        pytest.param(
            0,
            firmware.REPL_WINDOW_MS + firmware.WIPE_MS + 1_000,
            False,
            id="held-from-power-on-is-ignored",
        ),
        pytest.param(
            firmware.REPL_WINDOW_MS + 1, firmware.WIPE_MS - 1, False, id="short-hold-after-startup"
        ),
        pytest.param(firmware.REPL_WINDOW_MS + 1, firmware.WIPE_MS, True, id="hold-after-startup"),
    ],
)
def test_wipe_needs_a_fresh_hold_after_the_startup_window(
    pressed_at_ms: int, hold_ms: int, wiped: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bundle"
    deploy.build_bundle(root, "room-sensor")
    state = root / "esp32-room-sensor-state.json"
    state.write_text(json.dumps({"boot": 1, "s": "ab" * 32}))
    machine, cable = Machine(Clock()), Cable()
    stdin = module("stdin", buffer=Input(cable))
    ticks = [0]
    released_at_ms = pressed_at_ms + hold_ms
    end_ms = released_at_ms + 1_000

    class Poll:
        def register(self, stream: object, events: int) -> None:
            assert stream is stdin and events == 1

        def poll(self, timeout: int) -> list[tuple[object, int]]:
            return []

    class LoopEnded(Exception):
        pass

    def sleep(ms: int) -> None:
        # The room sensor's button is active low; the first loop pass runs at REPL_WINDOW_MS.
        button = machine.Pin.pins[BOOT_BUTTON_PIN]
        if ticks[0] == pressed_at_ms:
            button.value(0)
        ticks[0] += ms
        if ticks[0] == pressed_at_ms:
            button.value(0)
        if ticks[0] == released_at_ms:
            button.value(1)
        if ticks[0] >= end_ms:
            raise LoopEnded

    def diff(now: int, then: int) -> int:
        return now - then

    modules = {
        "machine": module("machine", Pin=machine.Pin, Timer=machine.Timer, WDT=machine.WDT),
        "esp32": module("esp32", mcu_temperature=Temperature().mcu_temperature),
        "esp": module("esp", osdebug=list[None]().append),
        "time": module("time", ticks_ms=lambda: ticks[0], ticks_diff=diff, sleep_ms=sleep),
        "sys": module("sys", stdin=stdin, stdout=module("stdout", buffer=Output(cable))),
        "select": module("select", POLLIN=1, poll=Poll),
        "micropython": module("micropython", kbd_intr=list[int]().append),
    }
    monkeypatch.setattr(firmware, "__import__", modules.__getitem__, raising=False)
    with pytest.raises(LoopEnded):
        firmware.run(str(root))
    assert (json.loads(state.read_text())["s"] is None) == wiped
