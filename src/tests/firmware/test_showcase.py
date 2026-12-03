"""Scripted S2 profiles through the authenticated node and firmware loop."""

import json
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from firmware.pico.bench import BENCH_CONFIRM_MS, BenchLED
from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    DHT_PIN,
    LAMP_PIN,
    LIGHT_PIN,
    SOIL_PIN,
    STOP_SENSE_PIN,
    PicoBricksRead,
)
from firmware.pico.deploy import build_bundle, manifest_for
from firmware.pico.limits import ACTUATION, LAMP_MAX_ON_MS
from firmware.pico.main import BUTTON_DEBOUNCE_MS, FileStorage
from neuromast.contract.tags import auth_tag
from neuromast.sim.port import Clock, Memory, Store
from tests.firmware.fakes import DHT, Machine, PicoPort, Pin, dht_module
from tests.support import AUTHORITY, THING, Gateway


@pytest.mark.parametrize("legacy", [True, False])
def test_plant_reads_pair_without_actuation_and_recover_an_open_probe(
    legacy: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()) if legacy else None)
    machine, clock = Machine(), Clock()
    soil_pin = SOIL_PIN if legacy else LIGHT_PIN
    board = PicoBricksRead(machine, clock, legacy=legacy, soil_pin=soil_pin, soil_open_max=128)
    profile = "picobricks-read-legacy" if legacy else "picobricks-read-reduced"
    port = PicoPort(clock, Memory(), bytes, board=board, manifest=manifest_for(profile))
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    refs = (
        ["soil_raw", "light_raw", "temperature", "humidity", "button"]
        if legacy
        else ["soil_raw", "button"]
    )
    assert gateway.call("describe", {})["refs"] == refs
    assert set(machine.adcs) == ({SOIL_PIN, LIGHT_PIN} if legacy else {soil_pin})
    assert set(machine.Pin.by_number) == (
        {BRICKS_BUTTON_PIN, DHT_PIN} if legacy else {BRICKS_BUTTON_PIN}
    )
    assert not machine.Pin.outputs and not machine.Timer.created
    for ref in ("lamp", "relay", "oled", "pump"):
        assert gateway.admit(ref, "cannot-act")["reason"] == "unsupported"
    adc = machine.adcs[soil_pin]
    adc.raw = 24_718
    assert gateway.call("read", {"refs": refs})["pack"][0] == {"n": "soil_raw", "v": 24_718}
    adc.raw = 128
    gone = gateway.call("read", {"refs": ["soil_raw"]})
    assert gone["unknown"] == [{"n": "soil_raw", "why": "open_circuit"}] and gone["pack"] == []
    adc.raw = 129
    recovered = gateway.call("read", {"refs": ["soil_raw"]})
    assert recovered["seq"] > gone["seq"] and recovered["pack"] == [{"n": "soil_raw", "v": 129}]


def test_bundle_digest_includes_verified_soil_settings(tmp_path: Path) -> None:
    profile = "picobricks-read-reduced"
    default, configured = tmp_path / "default", tmp_path / "configured"
    build_bundle(default, profile)
    build_bundle(configured, profile, soil_pin=27, soil_open_max=128)
    settings = json.loads((configured / "pico-build.json").read_text())
    assert settings["soil_pin"] == 27 and settings["soil_open_max"] == 128
    assert settings["fw"] != json.loads((default / "pico-build.json").read_text())["fw"]
    assert (configured / "manifest.json").read_bytes() == (default / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="only the original"):
        build_bundle(tmp_path / "relay", profile, relay=True)
    with pytest.raises(ValueError, match="ADC pin"):
        build_bundle(tmp_path / "conflict", "picobricks-read-legacy", soil_pin=27)
    with pytest.raises(ValueError, match="below ADC full scale"):
        build_bundle(tmp_path / "full-scale", profile, soil_open_max=65_535)


def press(gateway: Gateway, machine: Machine) -> None:
    button = machine.Pin[BRICKS_BUTTON_PIN]
    for level in (1, 0):
        button.value(level)
        gateway.poll()
        gateway.port.clock.ms += BUTTON_DEBOUNCE_MS
        gateway.poll()


@pytest.fixture
def bench(tmp_path: Path) -> tuple[Gateway, Machine, Store]:
    machine, clock = Machine(), Clock()
    storage = cast(Store, FileStorage(str(tmp_path / "state.json"), acting=True))
    port = PicoPort(
        clock,
        storage,
        bytes,
        board=BenchLED(machine, clock),
        manifest=manifest_for("bench-led"),
        acting=True,
    )
    gateway = Gateway(port)
    machine.Pin[STOP_SENSE_PIN].value(1)
    gateway.pair()
    gateway.hello()
    return gateway, machine, storage


def prepare_write(gateway: Gateway, cmd: str, duration: int) -> dict[str, Any]:
    c = gateway.admit("lamp", cmd)
    args = {"for_ms": duration}
    return {
        "ref": "lamp",
        "cmd": cmd,
        "args": args,
        "rev": c["rev"],
        "adm": {"nonce": c["nonce"], "end": c["end"]},
        "auth": auth_tag(
            AUTHORITY, THING, c["boot"], c["nonce"], c["end"], cmd, "lamp", c["rev"], args
        ),
    }


def test_bench_refuses_over_limit_late_and_unconfirmed_requests(
    bench: tuple[Gateway, Machine, Store],
) -> None:
    gateway, machine, _ = bench
    assert gateway.admit("lamp", "boot")["reason"] == "stop_latched"
    press(gateway, machine)  # Reset only.
    assert gateway.call("health", {})["interlocks"]["owner_enable"] == "open"
    refused = gateway.write("lamp", {"for_ms": 400}, "unconfirmed")
    assert (refused["reason"], refused["field"]) == ("interlock", "owner_enable")
    overlong = {"ref": "lamp", "args": {"for_ms": 900}, "cmd": "long"}
    rev = gateway.call("health", {})["rev"]
    dry = gateway.call("write", {**overlong, "rev": rev, "dry": True})
    assert (dry["reason"], dry["bound"], dry["dry"]) == ("out_of_range", LAMP_MAX_ON_MS, True)
    press(gateway, machine)
    live = gateway.write("lamp", {"for_ms": 900}, "long")
    assert (live["reason"], live["bound"]) == ("out_of_range", LAMP_MAX_ON_MS)
    late = prepare_write(gateway, "late", 400)
    gateway.port.clock.ms = late["adm"]["end"] + 1
    assert gateway.call("write", late)["reason"] == "expired"
    gateway.port.clock.ms += BENCH_CONFIRM_MS
    assert gateway.write("lamp", {"for_ms": 400}, "confirmation-expired")["field"] == "owner_enable"
    assert machine.Pin[LAMP_PIN].rises == 0


def test_bench_cutoff_and_duplicate_do_not_need_or_restart_usb(
    bench: tuple[Gateway, Machine, Store],
) -> None:
    gateway, machine, _ = bench
    press(gateway, machine)
    press(gateway, machine)
    params = prepare_write(gateway, "pulse", 400)
    result = gateway.call("write", params)
    lamp = machine.Pin[LAMP_PIN]
    assert result["state"] == "running" and lamp()
    duplicate = gateway.call("write", params)
    assert duplicate["dup"] and duplicate["until"] == result["until"] and lamp.rises == 1
    (timer,) = machine.Timer.created
    assert timer.period_ms == 400
    gateway.port.clock.ms = result["until"]
    timer.fire()  # Cutoff with no firmware loop or USB step.
    assert not lamp()
    duplicate = gateway.call("write", params)
    assert duplicate["dup"] and duplicate["state"] == "completed" and not lamp()
    assert gateway.call("read", {"cmd": "pulse"})["basis"] == "reported"
    assert gateway.write("lamp", {"for_ms": 400}, "new")["field"] == "owner_enable"
    assert lamp.rises == 1


def test_bench_series_stop_and_reboot_leave_led_off_until_new_local_confirmation(
    bench: tuple[Gateway, Machine, Store],
) -> None:
    gateway, machine, storage = bench
    press(gateway, machine)
    press(gateway, machine)
    gateway.write("lamp", {"for_ms": 400}, "pulse")
    lamp, sense = machine.Pin[LAMP_PIN], machine.Pin[STOP_SENSE_PIN]
    series_contact = Pin(1)

    def lit() -> bool:
        return bool(lamp() and series_contact())

    assert lit() and sense()

    # Open the independent series contact before signalling the sensed contact.
    # No USB or firmware loop runs here. Lamp current depends on both GPIO and contact.
    series_contact.value(0)
    assert lamp() and not lit()
    sense.value(0)
    assert not lamp()
    press(gateway, machine)
    assert gateway.call("health", {})["latched"] == [ACTUATION]
    series_contact.value(1)
    sense.value(1)
    assert gateway.admit("lamp", "still-latched")["reason"] == "stop_latched"
    assert not lamp()
    press(gateway, machine)
    assert not lamp() and gateway.call("health", {})["interlocks"]["owner_enable"] == "open"
    assert gateway.call("read", {"cmd": "pulse"})["state"] == "cancelled"

    # Power-cycle the script while a new pulse is on, retaining real firmware storage.
    press(gateway, machine)
    gateway.write("lamp", {"for_ms": 400}, "before-reboot")
    assert lamp()
    clock = Clock()
    board = BenchLED(machine, clock)
    assert not lamp()
    port = PicoPort(
        clock,
        storage,
        bytes,
        board=board,
        manifest=manifest_for("bench-led"),
        acting=True,
    )
    restarted = Gateway(port)
    restarted.hello()
    assert restarted.admit("lamp", "after-reboot")["reason"] == "stop_latched"
    press(restarted, machine)
    assert not lamp() and restarted.call("health", {})["interlocks"]["owner_enable"] == "open"
    assert restarted.call("read", {"cmd": "before-reboot"})["state"] == "unknown"
