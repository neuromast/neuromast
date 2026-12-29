"""Compile the selected channels into one read-only program per MicroPython board."""

from __future__ import annotations

import importlib.util
import json
import platform
import re
import secrets
import shutil
import sys
import termios
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from neuromast.contract.canonical import digest
from neuromast.serial_port import open_serial

if TYPE_CHECKING:
    from .schema import Board, Obj, Program, Read

IDENTITY = """import sys, machine, binascii, json
uid = binascii.hexlify(machine.unique_id()).decode()
family = sys.platform
"""
# MicroPython composes _machine from the carrier name and " with " plus MICROPY_HW_MCU_NAME.
# Match only that complete MCU suffix. The carrier name can contain a different family name.
ESP_VARIANT = """
variant = None
if family == 'esp32':
    banner = getattr(sys.implementation, '_machine', '')
    if ' with ' in banner:
        variant = {
            'ESP32': 'esp32',
            'ESP32-PICO-D4': 'esp32',
            'ESP32-PICO-V3-02': 'esp32',
            'ESP32-C3': 'esp32-c3',
            'ESP32-C3FH4': 'esp32-c3',
            'ESP32-S3': 'esp32-s3',
            'ESP32-S3-FN8': 'esp32-s3',
            'ESP32-S3-PICO-1-N8R2': 'esp32-s3',
        }.get(banner.split(' with ')[-1])
"""
PROBE = (
    IDENTITY
    + ESP_VARIANT
    + "print(json.dumps({'uid': uid, 'platform': family, 'variant': variant}))\n"
)

# Mirror firmware/pico/boards.py's read-only SHTC3 sequence on owner-selected pins.
# Never scan the bus. Other addresses can belong to actuators on the same carrier.
SHTC3 = r"""
def word(data, i):
    crc = 0xff
    for byte in data[i:i+2]:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 128 else 0)) & 255
    if crc == data[i+2]:
        return (data[i] << 8) | data[i+1]
    return None

def shtc3(sda, scl):
    import time
    pin = machine.Pin
    bus = machine.SoftI2C(sda=pin(sda, pin.IN), scl=pin(scl, pin.IN),
                          freq=100000, timeout=5000)
    bus.writeto(0x70, b'\x35\x17')
    try:
        time.sleep_ms(1)
        bus.writeto(0x70, b'\x78\x66')
        time.sleep_ms(15)
        data = bus.readfrom(0x70, 6)
    finally:
        bus.writeto(0x70, b'\xb0\x98')
    temp = word(data, 0)
    hum = word(data, 3)
    return (None if temp is None else round(-45 + 175 * temp / 65536, 2),
            None if hum is None else round(100 * hum / 65536, 2))
"""

# The owner registers pins. A program only selects channels and sample counts.
SAMPLER = """
if family != expected or uid != target:
    raise ValueError("wrong board")

def read_batch(requests):
    values = {}
    climate = {}
    for ref, index, count, metric in requests:
        mode, pin, scl = channels[index]
        try:
            if mode == 'adc':
                adc = machine.ADC(machine.Pin(pin))
                samples = [adc.read_u16() for _ in range(count)]
                samples.sort()
                value = samples[count // 2]
            elif mode == 'digital':
                value = bool(machine.Pin(pin, machine.Pin.IN).value())
            else:
                if pin not in climate:
                    climate[pin] = (None, None)
                    if mode == 'shtc3':
                        climate[pin] = shtc3(pin, scl)
                    else:
                        import dht
                        sensor = dht.DHT22(machine.Pin(pin))
                        sensor.measure()
                        climate[pin] = (sensor.temperature(), sensor.humidity())
                value = climate[pin][0 if metric == 'temperature' else 1]
            values[ref] = value
        except Exception:
            values[ref] = None
    return {'uid':uid, 'platform':family, 'values':values%s}
"""

RESIDENT = """
while True:
    line = sys.stdin.readline()
    if not line:
        break
    if len(line) > 3072:
        continue
    try:
        ticket, profile, batch = json.loads(line)
        if profile != installed or not 1 <= len(batch) <= 32:
            continue
        for ref, index, count, metric in batch:
            if not 0 <= index < len(channels) or count not in (1,3,5,7,9):
                raise ValueError()
        answer = read_batch(batch)
        answer['ticket'] = ticket
        print(json.dumps(answer))
    except Exception:
        pass
"""


def family(board: Board) -> str:
    return "rp2" if board.kind == "pico" else "esp32"


def requests_for(
    board: Board, name: str, program: Program
) -> list[tuple[str, int, int, str | None]]:
    from .schema import Read

    names = sorted(board.channels)
    return [
        (ref, names.index(step.channel), step.samples, step.metric)
        for ref, step in sorted(program.steps.items())
        if isinstance(step, Read) and step.device == name
    ]


def _identity(board: Board) -> str:
    if board.kind == "pico":
        return IDENTITY
    return (
        IDENTITY
        + ESP_VARIANT
        + f"if variant != {board.profile!r}:\n    raise ValueError('wrong board variant')\n"
    )


def _base(board: Board) -> str:
    channels = [(c.mode, c.pin, c.scl_pin) for _, c in sorted(board.channels.items())]
    return (
        _identity(board)
        + f"expected = {family(board)!r}\ntarget = {board.uid!r}\n"
        + f"channels = {channels!r}\n"
        + (SHTC3 if any(c.mode == "shtc3" for c in board.channels.values()) else "")
        + SAMPLER % (", 'variant':variant" if board.kind == "esp32" else "")
    )


def _profile(board: Board) -> str:
    return digest((_base(board) + RESIDENT).encode())


def compile_board(board: Board, name: str, program: Program) -> str:
    if board.deployment == "resident":
        return _base(board) + f"installed = {_profile(board)!r}\n" + RESIDENT
    return _base(board) + f"print(json.dumps(read_batch({requests_for(board, name, program)!r})))\n"


def installer(board: Board, source: str) -> str:
    """Never replace an existing entry point, even another Neuromast profile."""
    return (
        _identity(board)
        + f"""
import os
if uid != {board.uid!r} or family != {family(board)!r}:
    raise ValueError('wrong board')
code = {source.encode()!r}
if 'main.py' not in os.listdir():
    if 'nm_install.tmp' in os.listdir():
        raise ValueError('check interrupted installation')
    with open('nm_install.tmp','wb') as f:
        f.write(code)
    with open('nm_install.tmp','rb') as f:
        if f.read(len(code)+1) != code:
            raise ValueError('short write')
    os.rename('nm_install.tmp','main.py')
with open('main.py','rb') as f:
    if f.read(len(code)+1) != code:
        raise ValueError('another main.py is present')
print(json.dumps({{'installed':True}}))
"""
    )


def mpremote(port: str, source: str, *, reset: bool = False) -> Obj:
    from .process import exchange
    from .schema import decode

    if importlib.util.find_spec("mpremote") is None:
        raise ValueError("install neuromast[boards] to use MicroPython")
    command = [sys.executable, "-I", "-m", "mpremote", "connect", port, "exec", source]
    if reset:
        command += ["+", "reset"]
    return decode(exchange(command, b"", timeout=15))


def install(board: Board, source: str) -> None:
    if board.deployment != "resident":
        raise ValueError("this board is RAM-only")
    if mpremote(board.port, installer(board, source), reset=True).get("installed") is not True:
        raise ValueError("no installation confirmation")
    # USB CDC may disappear and re-enumerate on reset.
    time.sleep(1)
    deadline = time.monotonic() + 8
    while not Path(board.port).exists() and time.monotonic() < deadline:
        time.sleep(0.2)


def resident_read(board: Board, name: str, program: Program) -> Obj:
    from neuromast.conformance.transport import LinePort

    from .schema import decode

    ticket = secrets.token_hex(12)
    payload = (
        json.dumps(
            [ticket, _profile(board), requests_for(board, name, program)], separators=(",", ":")
        ).encode()
        + b"\n"
    )
    with open_serial(board.port) as fd:
        flags = termios.tcgetattr(fd)
        flags[4] = flags[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, flags)
        port = LinePort(fd, fd)
        port.write(payload)
        end = time.monotonic() + 5
        for _ in range(16):
            try:
                answer = decode(port.readline(end))
            except ValueError:
                continue
            if answer.get("ticket") == ticket:
                return answer
    raise ValueError("no matching board response")


def sample(board: Board, source: str, name: str, program: Program) -> Obj:
    result = (
        resident_read(board, name, program)
        if board.deployment == "resident"
        else mpremote(board.port, source)
    )
    if result.get("uid") != board.uid or result.get("platform") != family(board):
        raise ValueError("board identity mismatch")
    if board.kind == "esp32" and result.get("variant") != board.profile:
        raise ValueError("board variant mismatch")
    values: Any = result.get("values")
    if not isinstance(values, dict):
        raise ValueError("board sent no readings")
    return dict(result["values"])


def checked_value(board: Board, step: Read, value: object) -> int | float | bool:
    channel = board.channels[step.channel]
    if channel.mode == "digital" and type(value) is bool:
        return value
    if channel.mode == "adc" and type(value) is int and 0 <= value <= 65535:
        if channel.open_max is not None and value <= channel.open_max:
            raise ValueError("open_circuit")
        return value
    if (
        channel.mode in ("dht22", "shtc3")
        and isinstance(value, int | float)
        and not isinstance(value, bool)
    ):
        max_temp = 125 if channel.mode == "shtc3" else 80
        low, high = (-40, max_temp) if step.metric == "temperature" else (0, 100)
        if low <= value <= high:
            return value
    raise ValueError("invalid_sensor_value")


def host_info() -> Obj:
    model = Path("/proc/device-tree/model")
    if not model.is_file():
        model = Path("/sys/firmware/devicetree/base/model")
    machine = (
        model.read_bytes()[:160].rstrip(b"\0").decode(errors="replace") if model.is_file() else ""
    )
    return {
        "os": platform.system(),
        "architecture": platform.machine(),
        "model": machine,
        "jetson": "jetson" in machine.lower(),
        "pi_zero_2w": bool(
            re.fullmatch(r"Raspberry Pi Zero 2 ?W(?: Rev [0-9.]+)?", machine.strip(), re.I)
        ),
        "free_bytes": shutil.disk_usage(Path.home()).free,
    }


def discover() -> Obj:
    """List candidate device names. Never open a serial port during discovery."""
    ports = sorted(
        {
            str(path)
            for pattern in ("serial/by-id/*", "ttyACM*", "ttyUSB*", "cu.usb*")
            for path in Path("/dev").glob(pattern)
        }
    )
    return {
        "host": host_info(),
        "candidates": ports,
        "mpremote": importlib.util.find_spec("mpremote") is not None,
        "next": "Identify an idle, dedicated MicroPython board with fleet identify --port PORT.",
    }
