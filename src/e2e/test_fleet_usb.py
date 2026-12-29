"""Real mpremote and Unix MicroPython, with scripted pins and a pseudo-terminal for USB."""

import os
import pty
import select
import shutil
import subprocess
import tty
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from neuromast.fleet import boards, commission
from neuromast.fleet.schema import Board
from tests.fleet.test_boards import MACHINE, interpreter

DHT = """
class DHT22:
    def __init__(self, pin):
        assert pin.n == 4
    def measure(self):
        with open('measurements', 'a') as output:
            output.write('1')
    def temperature(self):
        return 26
    def humidity(self):
        return 51
"""

# Generic MicroPython firmware banner, ADC pin and digital pin for each scripted board.
PROFILES = {
    "pico": ("Raspberry Pi Pico with RP2040", 26, 10),
    "esp32": ("Generic ESP32 module with ESP32", 32, 21),
    "esp32-c3": ("ESP32C3 module with ESP32-C3", 1, 10),
    "esp32-s3": ("Generic ESP32S3 module with ESP32-S3", 1, 10),
}


def device(
    fd: int,
    folder: Path,
    kind: str,
    resident: bool,
    stop: Event,
    pins: Callable[[str, str], str],
) -> None:
    """Emulate the raw REPL framing, then execute exactly the received code with a pin shim."""
    platform = "esp32" if kind == "esp32" else "rp2"

    def read_until(marker: bytes) -> bytes:
        data = bytearray()
        while not data.endswith(marker):
            if not select.select([fd], [], [], 6)[0]:
                raise TimeoutError(f"mpremote did not send {marker!r}")
            data.extend(os.read(fd, 1))
        return bytes(data)

    # Deployment can validate a cold model for a while before it touches either board.
    while not select.select([fd], [], [], 0.25)[0]:
        if stop.is_set():
            return
    read_until(b"\x01")
    welcome = b"raw REPL; CTRL-B to exit\r\n>"
    os.write(fd, welcome)
    read_until(b"\x04")
    os.write(fd, b"MPY: soft reboot\r\n" + welcome)
    read_until(b"\x05A\x01")
    os.write(fd, b"R\x00")  # accept ordinary raw upload rather than raw paste
    source = read_until(b"\x04")[:-1].decode()
    os.write(fd, b"OK")
    result = subprocess.run(
        [interpreter(), "-c", pins(source, platform)],
        cwd=folder,
        capture_output=True,
        timeout=5,
    )
    assert not result.returncode, (result.stdout, result.stderr)
    os.write(fd, result.stdout + b"\x04\x04>")
    if resident:
        assert b"machine.reset()" in read_until(b"\x04")
        os.write(fd, b"OK")
    read_until(b"\x02")
    if resident:
        entry = pins((folder / "main.py").read_text(), platform)
        with subprocess.Popen(
            [interpreter(), "-c", entry], cwd=folder, stdin=fd, stdout=fd
        ) as boot:
            try:
                assert stop.wait(15)
            finally:
                boot.terminate()


def _identify_and_draft(port: str, profile: str, mode: str, uid: bytes) -> commission.Draft:
    identity = commission.identify(port)
    assert identity["uid"] == uid.hex()
    assert identity["platform"] == ("rp2" if profile == "pico" else "esp32")
    assert identity.get("variant") == (None if profile == "pico" else profile)
    _, adc, key = PROFILES[profile]
    draft = commission.Draft()
    draft.register(
        "probe",
        kind="pico" if identity["platform"] == "rp2" else "esp32",
        variant=identity.get("variant"),
        uid=identity["uid"],
        port=port,
        deployment=mode,
        channels={
            "sense": {"mode": "adc", "pin": adc, "open_max": 100},
            "key": {"mode": "digital", "pin": key},
            "air": {"mode": "dht22", "pin": 4},
        },
    )
    draft.read("soil", "probe", "sense", 300, samples=3)
    draft.read("pressed", "probe", "key", key == 10)
    draft.read("temperature", "probe", "air", 26, metric="temperature")
    draft.read("humidity", "probe", "air", 51, metric="humidity")
    return draft


@pytest.mark.parametrize("mode", ["ram", "resident"])
@pytest.mark.parametrize("profile", list(PROFILES))
def test_mpremote_to_sampler(tmp_path: Path, profile: str, mode: str) -> None:
    pytest.importorskip("mpremote")
    if not shutil.which("micropython"):
        pytest.skip("put the MicroPython Unix port on PATH")
    banner, adc, key = PROFILES[profile]
    kind = "pico" if profile == "pico" else "esp32"
    uid = bytes(range(8 if kind == "pico" else 6))
    (tmp_path / "dht.py").write_text(DHT)
    sources: list[str] = []

    def pins(source: str, platform: str) -> str:
        # Supply the modules imported by the original identification and sampling code.
        sources.append(source)
        return f"""import sys as runtime
{MACHINE}
sys.platform = {platform!r}
sys.implementation._machine = {banner!r}
machine.unique_id = lambda: {uid!r}
def checked_adc(pin):
    assert pin.n == {adc}
    return ADC(pin)
class CheckedPin(Pin):
    def value(self):
        assert self.n == {key}
        return super().value()
machine.ADC = checked_adc
machine.Pin = CheckedPin
runtime.modules['sys'] = sys
runtime.modules['machine'] = machine
{source}"""

    stop = Event()
    master, slave = pty.openpty()

    def serve() -> None:
        device(master, tmp_path, kind, False, stop, pins)  # Explicit identification.
        device(master, tmp_path, kind, mode == "resident", stop, pins)

    try:
        tty.setraw(slave)
        port = os.ttyname(slave)
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(serve)
            try:
                draft = _identify_and_draft(port, profile, mode, uid)
                plan = draft.plan(60)
                board = plan.site.devices["probe"]
                assert isinstance(board, Board)
                source = plan.scripts["probe"]
                polls = 3 if mode == "resident" else 1
                if mode == "resident":
                    boards.install(board, source)
                for count in range(1, polls + 1):
                    assert boards.sample(board, source, "probe", plan.program) == draft.readings
                    assert (tmp_path / "measurements").read_text() == "1" * count
            finally:
                stop.set()
                task.result(timeout=8)
        if mode == "resident":
            assert sources == [boards.PROBE, boards.installer(board, source), source]
            assert (tmp_path / "main.py").read_text() == source
        else:
            assert sources == [boards.PROBE, source]
            assert not (tmp_path / "main.py").exists()
    finally:
        os.close(master)
        os.close(slave)
