"""Scripted OLED driver failure and signed device budget checks."""

import sys
from pathlib import Path
from typing import cast

import pytest

from firmware.pico.boards import (
    OLED_ADDRESS,
    OLED_ENABLE_PIN,
    OLED_INIT,
    OLED_WIDTH,
    STOP_SENSE_PIN,
    NoticeOLED,
)
from firmware.pico.deploy import manifest_for
from firmware.pico.limits import OLED_MAX_ON_MS, OLED_MIN_GAP_MS, OLED_POWER_UP_MS
from firmware.pico.main import FileStorage
from neuromast.sim.port import Clock, Store
from tests.firmware.fakes import (
    DEFAULT_I2C_TIMEOUT_US,
    FRAMEBUF,
    NoticeMachine,
    Panel,
    PicoPort,
    transfer_us,
)
from tests.firmware.test_showcase import press
from tests.support import Gateway


@pytest.fixture
def oled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Gateway, NoticeMachine, Panel]:
    clock = Clock()
    machine = NoticeMachine(clock)
    panel = machine.panel
    write = panel.writeto

    def gated(address: int, data: bytes | bytearray, /) -> int:
        assert machine.Pin[OLED_ENABLE_PIN](), "the panel is written only while its gate is on"
        return write(address, data)

    def wait_for_power(ms: int) -> None:
        assert ms == OLED_POWER_UP_MS
        clock.ms += ms

    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    monkeypatch.setattr(panel, "writeto", gated)
    board = NoticeOLED(machine, clock, wait_for_power)
    machine.Pin[STOP_SENSE_PIN].value(1)
    storage = cast(Store, FileStorage(str(tmp_path / "state.json"), acting=True))
    port = PicoPort(
        clock, storage, bytes, board=board, manifest=manifest_for("oled-notice"), acting=True
    )
    gateway = Gateway(port, at=65_000)
    gateway.pair()
    gateway.hello()
    press(gateway, machine)  # Boot latch reset.
    return gateway, machine, panel


def test_oled_signed_writes_use_only_fixed_messages_and_charge_the_device_budget(
    oled: tuple[Gateway, NoticeMachine, Panel],
) -> None:
    gateway, machine, panel = oled
    gate = machine.Pin[OLED_ENABLE_PIN]
    (timer,) = machine.Timer.created
    clock = gateway.port.clock
    args = {"msg": "ready", "for_ms": OLED_MAX_ON_MS}

    press(gateway, machine)
    invalid = gateway.write("oled", {**args, "msg": "free_text"}, "invalid")
    assert (invalid["field"], invalid["reason"]) == ("msg", "out_of_range") and not gate()
    for run in range(3):
        press(gateway, machine)
        result = gateway.write("oled", args, f"notice-{run}", ttl_ms=2_500)
        assert result["state"] == "running" and gate()
        clock.ms = timer.deadline_ms
        timer.fire()
        assert not gate()
        gateway.poll()
        clock.ms += OLED_MIN_GAP_MS

    press(gateway, machine)
    refused = gateway.write("oled", args, "over-budget", ttl_ms=2_500)
    assert (refused["field"], refused["reason"], refused["bound"]) == (
        "on_ms_per_min",
        "over_budget",
        0,
    )
    assert not gate() and panel.inits == 3 and panel.text[0] == "Bench ready"
    assert panel.addresses == {OLED_ADDRESS} and max(panel.sizes) == 1 + OLED_WIDTH


def test_oled_bus_fault_cuts_power_and_latches_before_next_notice(
    oled: tuple[Gateway, NoticeMachine, Panel],
) -> None:
    gateway, machine, panel = oled
    press(gateway, machine)
    panel.fault = 5
    gateway.write("oled", {"msg": "ready", "for_ms": 1_000}, "fault")
    assert not machine.Pin[OLED_ENABLE_PIN]()
    gateway.poll()
    assert gateway.call("health", {})["latched"] == ["actuation"]
    assert gateway.call("read", {"cmd": "fault"})["state"] == "cancelled"
    assert gateway.admit("oled", "blocked")["reason"] == "stop_latched"


def test_a_whole_frame_in_one_write_times_out_where_page_writes_do_not() -> None:
    """The owner's panel refused a 1 KB frame at 100 kHz (real, 27 Nov) but took 128-byte pages."""
    panel = Panel().clocked(100_000, DEFAULT_I2C_TIMEOUT_US)
    panel.writeto(OLED_ADDRESS, OLED_INIT)
    frame = memoryview(bytearray(OLED_WIDTH * 8))
    with pytest.raises(OSError, match="timeout"):
        panel.writevto(OLED_ADDRESS, [b"\x40", frame])
    for page in range(8):
        panel.writeto(OLED_ADDRESS, bytes((0x00, 0x21, 0, OLED_WIDTH - 1, 0x22, page, page)))
        panel.writevto(OLED_ADDRESS, [b"\x40", frame[page * OLED_WIDTH : (page + 1) * OLED_WIDTH]])
    assert max(panel.sizes) == 1 + OLED_WIDTH


@pytest.mark.parametrize("freq", [100_000, 400_000])
def test_the_notice_paints_page_by_page_within_the_default_timeout_at_any_bench_rate(
    freq: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    machine = NoticeMachine(clock)
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    board = NoticeOLED(machine, clock, lambda _: None)
    machine.panel.clocked(freq, DEFAULT_I2C_TIMEOUT_US)  # As if the bus ran slower.
    board._message = "Check probe"  # pyright: ignore[reportPrivateUsage]
    board._paint()  # pyright: ignore[reportPrivateUsage]
    panel = machine.panel
    assert panel.text == ["Check probe"] + [""] * 7
    assert max(panel.sizes) == 1 + OLED_WIDTH
    assert transfer_us(max(panel.sizes), 100_000) < DEFAULT_I2C_TIMEOUT_US


def test_every_status_screen_write_fits_its_short_timeout_even_at_100_khz() -> None:
    from firmware.pico.status import STATUS_CHUNK, STATUS_TIMEOUT_US

    assert transfer_us(len(OLED_INIT), 100_000) < STATUS_TIMEOUT_US
    assert transfer_us(1 + STATUS_CHUNK, 100_000) < STATUS_TIMEOUT_US
    assert transfer_us(1 + OLED_WIDTH * 8, 100_000) > DEFAULT_I2C_TIMEOUT_US
