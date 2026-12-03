"""A DHT11 checksum error is an unknown `fault` reading, never an exception out of the loop.

MicroPython's dht driver raises OSError on a timeout but a bare Exception("checksum error")
when the five bytes do not sum. Everything here is scripted: no board has run this code.
"""

import sys

import pytest

from firmware.pico.boards import DHT_PERIOD_MS, PicoBricks, PicoBricksRead
from firmware.pico.deploy import manifest_for
from neuromast.sim.port import Clock, Memory
from tests.firmware.fakes import DHT, FRAMEBUF, Machine, PicoPort, dht_module
from tests.firmware.test_status import Rig
from tests.support import Gateway


@pytest.fixture
def dht(monkeypatch: pytest.MonkeyPatch) -> DHT:
    sensor = DHT()
    monkeypatch.setitem(sys.modules, "dht", dht_module(sensor))
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    return sensor


def test_board_returns_fault_for_a_checksum_error(dht: DHT) -> None:
    clock = Clock()
    board = PicoBricksRead(Machine(clock), clock, legacy=True)
    dht.checksum_ok = False
    assert board.read("temperature") == (None, "fault")
    assert board.read("humidity") == (None, "fault")
    dht.checksum_ok = True
    clock.ms += DHT_PERIOD_MS
    assert board.read("temperature") == (22, None)


def test_acting_loop_survives_a_checksum_error_in_a_read_and_a_report(dht: DHT) -> None:
    clock = Clock()
    board = PicoBricks(Machine(clock), clock, False)
    port = PicoPort(
        clock,
        Memory(),
        bytes,
        board=board,
        manifest=manifest_for("picobricks", False),
        acting=True,
        periods={2 * DHT_PERIOD_MS: ["temperature", "humidity"]},
    )
    gateway = Gateway(port, at=0)
    gateway.pair()
    gateway.hello()
    gateway.call("health", {})
    dht.checksum_ok = False
    clock.ms = DHT_PERIOD_MS
    result = gateway.call("read", {"refs": ["temperature"]})
    assert result["unknown"] == [{"n": "temperature", "why": "fault"}]
    measured = dht.measures
    clock.ms = 2 * DHT_PERIOD_MS
    (report,) = gateway.take(gateway.exchange(b""))
    assert report["method"] == "report"
    assert report["params"]["unknown"] == [
        {"n": "temperature", "why": "fault"},
        {"n": "humidity", "why": "fault"},
    ]
    assert dht.measures == measured + 1
    dht.checksum_ok = True
    clock.ms = 3 * DHT_PERIOD_MS
    result = gateway.call("read", {"refs": ["temperature"]})
    assert result["pack"] == [{"n": "temperature", "v": 22}]


def test_status_screen_sampling_survives_a_checksum_error(dht: DHT) -> None:
    rig = Rig(legacy=True)
    rig.run(1_500)
    assert rig.panel.text[4] == "temp    22 FRESH"
    dht.checksum_ok = False
    rig.run(2_100)
    assert rig.panel.text[4:6] == ["temp ----- UNKN", "hum  ----- UNKN"]
    assert rig.status is not None and rig.status.note is None
