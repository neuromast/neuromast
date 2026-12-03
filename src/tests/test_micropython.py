"""Run the serial golden vectors on the MicroPython Unix port."""

import shutil
import subprocess
from pathlib import Path

import pytest

from firmware.pico.deploy import build_bundle
from firmware.pico.wiring import write_check


@pytest.fixture
def micropython() -> str:
    binary = shutil.which("micropython") or shutil.which("/opt/homebrew/bin/micropython")
    if binary is None:
        pytest.skip("MicroPython Unix binary not found on PATH or at /opt/homebrew/bin/micropython")
    return binary


def test_serial_vectors_under_micropython(micropython: str) -> None:
    script = Path(__file__).with_name("micropython") / "replay.py"
    result = subprocess.run(
        [micropython, str(script)], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_built_pico_entry_point_imports_under_micropython(micropython: str, tmp_path: Path) -> None:
    bundle = tmp_path / "bench-led"
    build_bundle(bundle, "bench-led")
    smoke = 'from main import FileStorage; assert FileStorage("state.json", True).load()["latched"]'
    result = subprocess.run(
        [micropython, "-c", smoke],
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


STATUS_SMOKE = """
import json
from firmware.pico.boards import PicoBricksRead
from firmware.pico.status import StatusDisplay
from neuromast.node.core import Node

class Pin:
    IN = 0
    OUT = 1
    PULL_DOWN = 2
    def __init__(self, number, mode, pull=None, value=0):
        self.number = number
    def __call__(self):
        return 0

class ADC:
    def __init__(self, pin):
        pass
    def read_u16(self):
        return 24718

class Bus:
    def __init__(self):
        self.sizes = []
        self.lit = 0
    def writeto(self, address, data):
        assert address == 0x3C
        self.sizes.append(len(data))
    def writevto(self, address, vector):
        assert address == 0x3C and bytes(vector[0]) == b"\\x40"
        self.sizes.append(1 + len(vector[1]))
        self.lit += sum(1 for byte in bytes(vector[1]) if byte)

class Machine:
    Pin = Pin
    ADC = ADC
    def __init__(self):
        self.bus = Bus()
    def I2C(self, bus, sda, scl, freq, timeout):
        assert (bus, freq, timeout) == (0, 200000, 5000)
        return self.bus

class Storage:
    def load(self):
        return {}
    def save(self, kept):
        pass

now = [0]
clock = lambda: now[0]
machine = Machine()
board = PicoBricksRead(machine, clock, legacy=False, soil_open_max=128)
status = StatusDisplay(machine, clock)
status.show_now(status.BOOT)
assert machine.bus.sizes[0] == 26 and max(machine.bus.sizes) == 33 and machine.bus.lit
manifest = open("manifest.json", "rb").read()
build = json.load(open("pico-build.json"))
node = Node(manifest, build["fw"], board, clock, Storage(), lambda n: bytes(n))
status.start(node, board)
for _ in range(1500):
    node.poll()
    status.tick(now[0])
    now[0] += 1
rows = status.frame(now[0])
assert rows[0][:8] == "UNPAIRED" and rows[1] == "ses none 0:00:01", rows
assert rows[2] == "soil 24718 FRESH" and rows[7] == "no refusal", rows
assert status.note is None and status.frames == 2
print("status ok")
"""


def test_built_status_screen_renders_under_micropython(micropython: str, tmp_path: Path) -> None:
    bundle = tmp_path / "status"
    build_bundle(bundle, "picobricks-read-reduced", status_oled=True)
    result = subprocess.run(
        [micropython, "-c", STATUS_SMOKE],
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0 and "status ok" in result.stdout, result.stdout + result.stderr


SENSORS_SMOKE = """
import json
from firmware.pico.boards import PicoBricksSensors, shtc3_crc
from neuromast.node.core import Node

class Pin:
    IN = 0
    OUT = 1
    PULL_DOWN = 2
    made = []
    def __init__(self, number, mode, pull=None, value=0):
        assert mode == Pin.IN
        Pin.made.append((number, pull))
    def __call__(self):
        return 0

RAW = {26: 320, 27: 4000, 28: 24718}

class ADC:
    def __init__(self, pin):
        self.pin = pin
    def read_u16(self):
        return RAW[self.pin]

def word(value):
    data = bytes(((value >> 8) & 0xFF, value & 0xFF))
    return data + bytes((shtc3_crc(data),))

class Bus:
    def __init__(self):
        self.addresses = set()
        self.commands = []
        self.bad = False
    def writeto(self, address, data):
        self.addresses.add(address)
        self.commands.append(bytes(data))
    def readfrom_into(self, address, data):
        self.addresses.add(address)
        frame = word(25128) + word(30147)
        data[:] = frame[:5] + bytes((frame[5] ^ 0xFF,)) if self.bad else frame

class Machine:
    Pin = Pin
    ADC = ADC
    def __init__(self):
        self.bus = Bus()
    def I2C(self, bus, sda, scl, freq, timeout):
        assert (bus, freq, timeout) == (0, 100000, 5000)
        return self.bus

class Storage:
    def load(self):
        return {}
    def save(self, kept):
        pass

now = [0]
waits = []
machine = Machine()
build = json.load(open("pico-build.json"))
board = PicoBricksSensors(
    machine, lambda: now[0], waits.append, soil_pin=build["soil_pin"],
    soil_open_max=build["soil_open_max"], soil_pull_down=build["soil_pull_down"],
)
node = Node(open("manifest.json", "rb").read(), build["fw"], board, lambda: now[0], Storage(),
            lambda n: bytes(n))
assert node.props == ["soil_raw", "temperature", "humidity", "light_raw", "pot_raw", "button"]
values = [board.read(name) for name in node.props]
assert values == [
    (24718, None), (22.1, None), (46.0, None), (4000, None), (320, None), (False, None)
], values
assert machine.bus.commands == [b"\\x35\\x17", b"\\x78\\x66", b"\\xb0\\x98"]
assert waits == [1, 15] and machine.bus.addresses == {0x70}
assert (28, Pin.PULL_DOWN) in Pin.made and build["soil_pull_down"]
machine.bus.bad = True
now[0] = 2000
assert board.read("humidity") == (None, "fault") and board.read("temperature") == (22.1, None)
RAW[28] = 4500
assert board.read("soil_raw") == (None, "open_circuit")
print("sensors ok")
"""


def test_built_sensor_profile_reads_under_micropython(micropython: str, tmp_path: Path) -> None:
    bundle = tmp_path / "sensors"
    build_bundle(
        bundle, "picobricks-read-sensors", soil_pin=28, soil_open_max=4_500, soil_pull_down=True
    )
    result = subprocess.run(
        [micropython, "-c", SENSORS_SMOKE],
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0 and "sensors ok" in result.stdout, result.stdout + result.stderr


PICO2W_SMOKE = """
from firmware.pico import main, pico2w
from firmware.pico.bench import BenchLED

class Pin:
    IN = 0
    OUT = 1
    PULL_DOWN = 2
    PULL_UP = 3
    IRQ_FALLING = 4
    IRQ_RISING = 8
    pins = {}
    def __init__(self, number, mode, pull=None, value=0):
        self.number = number
        self.level = 1 if pull == Pin.PULL_UP else value
        self.trigger = None
        Pin.pins[number] = (self, mode, pull)
    def __call__(self):
        return self.level
    def value(self, level):
        self.level = level
    def irq(self, handler, trigger, hard):
        self.trigger = trigger

class Timer:
    ONE_SHOT = 0
    def __init__(self, number):
        pass

class Machine:
    Pin = Pin
    Timer = Timer
    def ADC(self, pin):
        return pin
    def disable_irq(self):
        return 0
    def enable_irq(self, state):
        pass

images = {"machine": Machine()}
main.__import__ = lambda name: images[name] if name in images else __import__(name)
pico2w.install(main)
adapter = main.__import__("machine")
assert adapter is main.__import__("machine") and main.__import__("json") is __import__("json")
board = BenchLED(adapter, lambda: 0)
stop, mode, pull = Pin.pins[16]
assert pull == Pin.PULL_UP and stop.trigger == Pin.IRQ_RISING and not board.stop_closed()
stop.level = 0
assert board.stop_closed() and board.reset_stop()
assert board.button_pressed() is False and adapter.Pin.button.failed
for refused in ((lambda: adapter.Pin(25, Pin.OUT)), (lambda: adapter.ADC(29)),
                (lambda: adapter.Pin(12, Pin.IN, Pin.PULL_DOWN))):
    try:
        refused()
    except ValueError:
        pass
    else:
        raise AssertionError("not refused")
print("pico2w ok")
"""


def test_built_pico2w_adapter_runs_under_micropython(micropython: str, tmp_path: Path) -> None:
    bundle = tmp_path / "pico2w"
    build_bundle(bundle, "bench-led", board="pico2w")
    result = subprocess.run(
        [micropython, "-c", PICO2W_SMOKE],
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0 and "pico2w ok" in result.stdout, result.stdout + result.stderr


WIRING_MACHINE = """
RAW = {RAW}


class Pin:
    IN = 0
    OUT = 1
    PULL_DOWN = 2
    PULL_UP = 3
    pulls = {{}}

    def __init__(self, number, mode, pull=None, value=0):
        assert mode == Pin.IN, "the wiring check drives nothing"
        Pin.pulls[number] = pull


class ADC:
    def __init__(self, pin):
        self.pin = pin

    def read_u16(self):
        if RAW is not None:
            return RAW
        pull = Pin.pulls.get(self.pin)
        return 288 if pull == Pin.PULL_DOWN else 65535 if pull == Pin.PULL_UP else 4100
"""


@pytest.mark.parametrize(
    ("raw", "verdict"),
    [(None, "open, no path to the pin"), (24_718, "connected, about 24718")],
)
def test_wiring_check_runs_as_written_under_micropython(
    micropython: str, tmp_path: Path, raw: int | None, verdict: str
) -> None:
    """Run the exact file `mpremote run` would send, against a scripted `machine` module."""
    script = write_check(tmp_path, 28)
    (tmp_path / "machine.py").write_text(WIRING_MACHINE.format(RAW=raw))
    result = subprocess.run(
        [micropython, script.name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "wiring check GP28 (read-only; nothing written to flash)"
    assert lines[-1] == verdict
