"""Opt-in discovery and authenticated reads on a pre-installed ESP32 board."""

import os
import secrets
from pathlib import Path
from typing import cast

import pytest

from neuromast.conformance.transport import RX, Exchange, Target, open_target
from neuromast.contract.keys import session_keys


@pytest.mark.usefixtures("esp32_opt_in")
@pytest.mark.parametrize(
    ("profile", "refs"),
    [
        ("c3-button-led", ["button"]),
        ("room-sensor", ["temperature", "contact"]),
        ("cyberbrick-core", ["button"]),
    ],
)
def test_esp32_discovery_and_reads(profile: str, refs: list[str]) -> None:
    if os.environ.get("NEUROMAST_E2E_ESP32_PROFILE") != profile:
        pytest.skip(f"select the pre-installed {profile} profile in NEUROMAST_E2E_ESP32_PROFILE")
    port = os.environ.get("NEUROMAST_E2E_ESP32_PORT")
    path = os.environ.get("NEUROMAST_E2E_ESP32_LINK_KEY_FILE")
    if not port or not path:
        pytest.fail("set the ESP32 port and private link-key file for the paired board")
    link = bytes.fromhex(Path(path).read_text().strip())
    assert len(link) == 32, "link-key file must contain the paired device's hex link key"
    with open_target(Target.parse(f"serial:{port}")) as serial:
        exchange = Exchange(serial, serial=True)
        probe = exchange.request("describe", {}, "describe.probe_result")
        assert probe["paired"] is True and probe["model"] == f"nm-{profile}@0.1.0"
        ng = secrets.token_hex(16)
        hello = exchange.request(
            "hello",
            {"v": "nm05", "thing": probe["thing"], "ng": ng, "rx": RX},
            "hello.result",
            link=link,
        )
        assert hello["ng"] == ng
        keys = session_keys(link, ng, cast(str, hello["nd"]))
        exchange.outbound, exchange.inbound = keys.g2d, keys.d2g
        exchange.peer_rx = cast(int, hello["rx"])
        health = exchange.request("health", {}, "health.result")
        read = exchange.request("read", {"refs": refs}, "read.result")
        assert read["boot"] == health["boot"] == hello["boot"]
        assert sorted(entry["n"] for entry in cast(list[dict[str, str]], read["pack"])) == (
            sorted(refs)
        )
        assert not read.get("unknown")
        if profile == "room-sensor":
            by_ref = {entry["n"]: entry for entry in read["pack"]}
            assert type(by_ref["temperature"]["v"]) in (int, float)
            assert by_ref["contact"]["vs"] in ("open", "closed")
