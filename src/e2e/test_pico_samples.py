"""On a paired Pico, read the selected sample without sending a write."""

import os
import re
import secrets
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from firmware.pico.keypad import KEYPAD_BUTTONS
from neuromast.conformance.transport import RX, Exchange, Target, open_target
from neuromast.contract.keys import session_keys


@pytest.fixture
def sample_route(pico_port: str) -> Generator[tuple[str, Exchange]]:
    key_path = os.environ.get("PICO_LINK_KEY_FILE")
    if not key_path:
        pytest.fail("set PICO_LINK_KEY_FILE to the paired Pico's private link-key file")
    key_hex = Path(key_path).read_bytes().strip()
    if not re.fullmatch(rb"[0-9a-f]{64}", key_hex):
        pytest.fail("PICO_LINK_KEY_FILE must contain 64 lower-case hex digits")
    link = bytes.fromhex(key_hex.decode())

    with open_target(Target.parse(f"serial:{pico_port}")) as port:
        exchange = Exchange(port, serial=True)
        probe = exchange.request("describe", {}, "describe.probe_result")
        assert probe["paired"] is True, "pair the sample at the local console first"
        thing, model = probe["thing"], probe["model"]
        assert isinstance(thing, str) and isinstance(model, str)
        nonce = secrets.token_hex(16)
        hello = exchange.request(
            "hello", {"v": "nm05", "thing": thing, "ng": nonce, "rx": RX}, "hello.result", link=link
        )
        peer_nonce, peer_rx = hello["nd"], hello["rx"]
        assert hello["ng"] == nonce and isinstance(peer_nonce, str) and isinstance(peer_rx, int)
        keys = session_keys(link, nonce, peer_nonce)
        exchange.outbound, exchange.inbound, exchange.peer_rx = keys.g2d, keys.d2g, peer_rx
        yield model, exchange


def reads(route: tuple[str, Exchange], profile: str, refs: list[str]) -> dict[str, Any]:
    model, exchange = route
    assert model == f"nm-{profile}@0.1.0", "select the node flashed for this sample"
    result: Any = exchange.request("read", {"refs": refs}, "read.result")
    values = {entry["n"]: entry.get("v", entry.get("vb")) for entry in result["pack"]}
    assert set(values) == set(refs), result
    return values


def test_enviro_monitor(sample_route: tuple[str, Exchange]) -> None:
    refs = ["temperature", "humidity", "pressure", "gas_resistance", "illuminance"]
    values = reads(sample_route, "enviro-plus", refs)
    assert all(type(value) in (int, float) for value in values.values())


def test_soil_watch(sample_route: tuple[str, Exchange]) -> None:
    values = reads(sample_route, "picobricks-read-reduced", ["soil_raw"])
    assert type(values["soil_raw"]) is int


def test_read_sensors(sample_route: tuple[str, Exchange]) -> None:
    model, exchange = sample_route
    assert model == "nm-picobricks-read-sensors@0.1.0", "select the node flashed for this sample"
    refs = ["soil_raw", "temperature", "humidity", "light_raw", "pot_raw", "button"]
    result: Any = exchange.request("read", {"refs": refs}, "read.result")
    values = {entry["n"]: entry.get("v", entry.get("vb")) for entry in result["pack"]}
    unknown = {entry["n"]: entry["why"] for entry in result.get("unknown", [])}
    # A resistive probe in air is an open circuit, the same as an unplugged one.
    assert set(unknown) <= {"soil_raw"}, result
    assert unknown.get("soil_raw", "open_circuit") == "open_circuit", result
    assert set(values) | set(unknown) == set(refs), result
    assert type(values["light_raw"]) is int and type(values["pot_raw"]) is int
    assert type(values.get("soil_raw", 0)) is int
    assert -40 <= values["temperature"] <= 125 and 0 <= values["humidity"] <= 100
    assert values["button"] is False, "release the button for the idle read"


def test_led_pulse_with_stop(sample_route: tuple[str, Exchange]) -> None:
    values = reads(sample_route, "bench-led", ["button"])
    assert values["button"] is False
    health = sample_route[1].request("health", {}, "health.result")
    assert health["latched"] == ["actuation"] and health["leases"] == []


def test_oled_notice(sample_route: tuple[str, Exchange]) -> None:
    values = reads(sample_route, "oled-notice", ["button"])
    assert values["button"] is False
    health = sample_route[1].request("health", {}, "health.result")
    assert health["latched"] == ["actuation"] and health["leases"] == []


def test_keypad_status_board(sample_route: tuple[str, Exchange]) -> None:
    values = reads(sample_route, "keypad-status-board", list(KEYPAD_BUTTONS))
    assert all(value is False for value in values.values()), "release the keypad for the idle read"
    health = sample_route[1].request("health", {}, "health.result")
    assert health["latched"] == ["actuation"] and health["leases"] == []
