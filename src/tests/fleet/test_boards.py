"""Run both generated board programs, including the installer, against scripted pins."""

import os
import pty
import shutil
import subprocess
import sys
import termios
import tty
from pathlib import Path
from typing import Any

import pytest

from neuromast.fleet import Fleet, Program, Site, boards, initialize
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Board, Obj, decode

TARGET = "0123456789ab"
MACHINE = """
import json, sys
class Firmware:
    _machine = 'Scripted carrier with ESP32-C3'
class Runtime:
    implementation = Firmware()
    stdin = sys.stdin
sys = Runtime()

class Pin:
    IN = 0
    def __init__(self, n, mode=None):
        self.n=n
    def value(self):
        return self.n==10

class ADC:
    def __init__(self, pin):
        self.data=[300,900,20]
    def read_u16(self):
        return self.data.pop(0)

class Machine:
    pass
machine = Machine()
machine.Pin = Pin
machine.ADC = ADC
uid = '0123456789ab'
"""


def graph(port: str, kind: str = "pico", mode: str = "ram") -> Plan:
    site = Site.model_validate(
        {
            "version": 1,
            "devices": {
                "probe": {
                    "kind": kind,
                    **({"variant": "esp32-c3"} if kind == "esp32" else {}),
                    "port": port,
                    "uid": TARGET,
                    "deployment": mode,
                    "channels": {
                        "sense": {
                            "mode": "adc",
                            "pin": 26 if kind == "pico" else 1,
                            "open_max": 100,
                        },
                        "key": {"mode": "digital", "pin": 10},
                    },
                }
            },
        }
    )
    program = Program.model_validate(
        {
            "version": 1,
            "name": "board_test",
            "interval_s": 5,
            "steps": {
                "soil": {"op": "read", "device": "probe", "channel": "sense", "samples": 3},
                "pressed": {"op": "read", "device": "probe", "channel": "key"},
                "dry": {"op": "threshold", "source": "soil", "test": "above", "value": 200},
            },
        }
    )
    return Plan.build(site, program)


def script(source: str, platform: str) -> str:
    return source.replace(boards.IDENTITY, MACHINE + f"family = {platform!r}\n", 1)


def interpreter() -> str:
    return shutil.which("micropython") or sys.executable


@pytest.mark.parametrize(("kind", "platform"), [("pico", "rp2"), ("esp32", "esp32")])
def test_median_and_identity_gate(kind: str, platform: str, tmp_path: Path) -> None:
    plan = graph("/dev/ttyUSB0", kind)
    source = plan.scripts["probe"]
    raw = subprocess.check_output(
        [interpreter(), "-c", script(source, platform)], cwd=tmp_path, timeout=5
    )
    assert decode(raw)["values"] == {"soil": 300, "pressed": True}
    assert list(tmp_path.iterdir()) == []
    other = subprocess.run(
        [interpreter(), "-c", script(source, "wrong")], capture_output=True, cwd=tmp_path, timeout=5
    )
    assert other.returncode != 0 and b"wrong board" in other.stdout + other.stderr


def test_resident_installer_preserves_other_software(tmp_path: Path) -> None:
    plan = graph("/dev/ttyACM0", mode="resident")
    board = plan.site.devices["probe"]
    assert isinstance(board, Board)
    code = plan.scripts["probe"]
    install = script(boards.installer(board, code), "rp2")
    cmd = [interpreter(), "-c", install]
    for _ in range(2):
        assert decode(subprocess.check_output(cmd, cwd=tmp_path, timeout=5)) == {"installed": True}
        assert (tmp_path / "main.py").read_text() == code
    (tmp_path / "main.py").write_text("keep this")
    assert subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=5).returncode != 0
    assert (tmp_path / "main.py").read_text() == "keep this"
    assert not (tmp_path / "nm_install.tmp").exists()


def test_resident_program_over_a_real_terminal(tmp_path: Path) -> None:
    master, slave = pty.openpty()
    try:
        tty.setraw(slave)
        plan = graph(os.ttyname(slave), mode="resident")
        board = plan.site.devices["probe"]
        assert isinstance(board, Board)
        source = plan.scripts["probe"]
        code = script(source, "rp2")
        with subprocess.Popen(
            [interpreter(), "-c", code],
            stdin=master,
            stdout=master,
            stderr=subprocess.DEVNULL,
            cwd=tmp_path,
        ) as child:
            try:
                for _ in range(2):
                    assert boards.sample(board, source, "probe", plan.program) == {
                        "soil": 300,
                        "pressed": True,
                    }
            finally:
                child.terminate()
                child.wait(timeout=5)
    finally:
        os.close(master)
        os.close(slave)


def test_board_batches_approval_and_open_circuit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = graph("/dev/ttyUSB1")
    initialize(tmp_path, plan.site)
    calls: list[str] = []
    value = 500

    def emulate(port: str, source: str, **kwargs: Any) -> Obj:
        calls.append(source)
        return {"uid": TARGET, "platform": "rp2", "values": {"soil": value, "pressed": False}}

    monkeypatch.setattr(boards, "mpremote", emulate)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(plan.program)["revision"]
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        assert not calls
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["facts"]["dry"]["value"] is True
        assert calls == [plan.scripts["probe"]]
        with pytest.raises(ValueError, match="cooldown"):
            fleet.run(rev)
        value = 10
        fleet.db.execute("UPDATE slot SET last_io=0")
        fleet.db.commit()
        result = fleet.run(rev)
        assert result["outcome"] == "degraded"
        assert result["facts"]["soil"]["reason"] == "open_circuit"
        assert result["facts"]["dry"]["value"] is None
        assert result["facts"]["pressed"]["value"] is False
        fleet.authorize(rev, approve=False)
        assert not fleet.status()["running"]
        with pytest.raises(PermissionError):
            fleet.deploy(rev)


@pytest.mark.parametrize(
    "change",
    [
        {"port": "auto"},
        {"port": "/dev/../tmp/a"},
        {"uid": "invalid"},
        {"channels": {"bad": {"mode": "adc", "pin": 22}}},
        {"channels": {"one": {"mode": "adc", "pin": 26}, "two": {"mode": "digital", "pin": 26}}},
    ],
)
def test_bad_wiring(change: Obj) -> None:
    board = graph("/dev/ttyACM0").site.devices["probe"]
    with pytest.raises(ValueError):
        Board.model_validate(board.model_dump() | change)


def test_terminal_disconnect_is_an_unknown_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = graph("/dev/ttyACM1")
    initialize(tmp_path, plan.site)

    def lost(*args: Any) -> None:
        raise termios.error(5, "disconnected")

    monkeypatch.setattr(boards, "sample", lost)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(plan.program)["revision"]
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert result["outcome"] == "failed"
        assert all(f["state"] == "unknown" for f in result["facts"].values())
        assert not fleet.status()["running"]


@pytest.mark.parametrize("fault", ["none", "temp_crc", "humidity_crc", "nack"])
def test_picobricks_one_transaction_and_independent_crc(tmp_path: Path, fault: str) -> None:
    from firmware.pico.boards import shtc3_crc

    examples = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    site = decode((examples / "picobricks-site.json").read_bytes())
    site["devices"]["carrier"]["uid"] = TARGET
    program = Program.model_validate_json((examples / "picobricks-program.json").read_bytes())
    plan = Plan.build(Site.model_validate(site), program)
    temp = (25128).to_bytes(2, "big")
    hum = (30147).to_bytes(2, "big")
    frame = temp + bytes([shtc3_crc(temp) ^ (fault == "temp_crc")])
    frame += hum + bytes([shtc3_crc(hum) ^ (fault == "humidity_crc")])
    bus = r"""
import time
if not hasattr(time, 'sleep_ms'):
    time.sleep_ms = lambda ms: None
calls = []
class Bus:
    def __init__(self, sda, scl, freq, timeout):
        assert (sda.n, scl.n, freq, timeout) == (4, 5, 100000, 5000)
    def writeto(self, address, data):
        calls.append((address, data))
    def readfrom(self, address, count):
        calls.append((address, count))
        if nack:
            raise OSError()
        return frame
machine.SoftI2C = Bus
"""
    code = script(plan.scripts["carrier"], "rp2")
    code = code.replace("family = 'rp2'", bus + "\nfamily = 'rp2'")
    code = f"frame = {frame!r}\nnack = {fault == 'nack'!r}\n" + code
    code += r"""
assert calls == [(112, b'\x35\x17'), (112, b'\x78\x66'), (112, 6), (112, b'\xb0\x98')]
"""
    output = subprocess.check_output([interpreter(), "-c", code], cwd=tmp_path, timeout=5)
    readings = decode((examples / "picobricks-readings.json").read_bytes())
    if fault in ("temp_crc", "nack"):
        readings["temperature"] = None
    if fault in ("humidity_crc", "nack"):
        readings["humidity"] = None
    assert decode(output)["values"] == readings


@pytest.mark.parametrize("scl", [None, 4, 10, 25])
def test_shtc3_requires_a_distinct_exposed_clock_pin(scl: int | None) -> None:
    board = graph("/dev/ttyUSB1").site.devices["probe"].model_dump()
    board["channels"]["air"] = {"mode": "shtc3", "pin": 4, "scl_pin": scl}
    with pytest.raises(ValueError):
        Board.model_validate(board)
