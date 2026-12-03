"""Opt-in check of a PicoBricks light sensor with an owner-operated LED."""

import os
import re
import secrets
from pathlib import Path

import pytest

from neuromast.conformance.transport import RX, Exchange, Target, open_target
from neuromast.contract.keys import session_keys


def read_light(exchange: Exchange, boot: str) -> int:
    result = exchange.request("read", {"refs": ["light_raw"]}, "read.result")
    assert result["boot"] == boot, "Pico rebooted during the light check"
    samples = result["pack"]
    assert isinstance(samples, list) and len(samples) == 1, "Pico returned no light sample"
    (sample,) = samples
    assert isinstance(sample, dict) and sample["n"] == "light_raw"
    value = sample["v"]
    assert type(value) is int and 0 <= value <= 65535
    return value


def test_pico_led_loop(pico_port: str) -> None:
    key_path = os.environ.get("PICO_LINK_KEY_FILE")
    if not key_path:
        pytest.fail("set PICO_LINK_KEY_FILE to the paired Pico's private link-key file")
    key_hex = Path(key_path).read_bytes().strip()
    if not re.fullmatch(rb"[0-9a-f]{64}", key_hex):
        pytest.fail("PICO_LINK_KEY_FILE must contain 64 lower-case hex digits")
    link = bytes.fromhex(key_hex.decode())
    min_delta = int(os.environ.get("PICO_LIGHT_MIN_DELTA", "0"))
    if not 1 <= min_delta <= 65535:
        pytest.fail("set PICO_LIGHT_MIN_DELTA to a positive raw-count threshold for the rig")

    target = Target.parse(f"serial:{pico_port}")
    with open_target(target) as port:
        exchange = Exchange(port, serial=True)
        probe = exchange.request("describe", {}, "describe.probe_result")
        assert probe["paired"] is True and probe["model"] == "nm-picobricks@0.1.0"
        thing = probe["thing"]
        assert isinstance(thing, str)
        nonce = secrets.token_hex(16)
        hello = exchange.request(
            "hello", {"v": "nm05", "thing": thing, "ng": nonce, "rx": RX}, "hello.result", link=link
        )
        assert hello["ng"] == nonce
        peer_nonce, peer_rx, boot = hello["nd"], hello["rx"], hello["boot"]
        assert isinstance(peer_nonce, str) and isinstance(peer_rx, int) and isinstance(boot, str)
        keys = session_keys(link, nonce, peer_nonce)
        exchange.outbound, exchange.inbound, exchange.peer_rx = keys.g2d, keys.d2g, peer_rx

        input("Switch the bench LED off and press Enter. ")
        dark = read_light(exchange, boot)
        try:
            input("Switch the bench LED on and press Enter. ")
            lit = read_light(exchange, boot)
        finally:
            input("Switch the bench LED off and press Enter. ")
        assert abs(lit - dark) >= min_delta, "Light change was below the rig's threshold"
