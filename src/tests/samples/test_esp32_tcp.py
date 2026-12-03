"""Simulated TCP diagnostics, ESP32 link loss and MicroPython loopback replay."""

import json
import select
import shutil
import socket
import subprocess
import sys
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event

import pytest

from examples.esp32.simulation import Device
from firmware.esp32.boards import LightBoard
from firmware.esp32.deploy import build_bundle
from firmware.esp32.limits import ACTUATION
from firmware.esp32.net import LinkLost, SocketLoop
from neuromast.cli import main
from neuromast.contract.canonical import digest
from neuromast.gateway.authority import Service
from tests.gateway.test_tcp_port import loopback
from tests.support import LINK, SECRET, THING, VECTORS

SRC = Path(__file__).resolve().parents[2]
SAMPLE = SRC / "examples/esp32/tcp-route"
REFERENCE = SRC / "tests/micropython"


def device_for(tmp_path: Path, profile: str = "room-sensor", *, paired: bool = True) -> Device:
    bundle = tmp_path / "bundle"
    fw = build_bundle(bundle, profile)
    manifest = (bundle / "manifest.json").read_bytes()
    device = Device(profile, manifest, fw)
    device.press()
    if paired:
        with closing(Service(":memory:", device.clock, rand=lambda _: SECRET)) as service:
            maker = json.loads(manifest)
            assert service.pair(device, maker["version"]["model"], fw, digest(manifest)) == THING
    return device


@contextmanager
def stream_pair() -> Generator[tuple[socket.socket, socket.socket]]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2) as client:
            node, _ = listener.accept()
            with node:
                yield client, node


def test_tcp_sample_mcp_facts_and_link_loss() -> None:
    result = subprocess.run(
        [sys.executable, str(SAMPLE / "client.py")],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not result.stderr
    assert result.stdout == (SAMPLE / "output.txt").read_text()


def test_tcp_sample_uses_room_sensor_wiring() -> None:
    room_sensor_wiring = SAMPLE.parent / "room-sensor/wiring.json"
    assert json.loads((SAMPLE / "wiring.json").read_text()) == json.loads(
        room_sensor_wiring.read_text()
    )


def test_tcp_doctor_and_conformance_read_authenticated_room_sensor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    device = device_for(tmp_path)
    key_file = tmp_path / "public-vector-link"
    key_file.write_text(LINK.hex() + "\n")
    idle = Event()

    def peer(listener: socket.socket) -> None:
        for _ in range(2):
            stream, _ = listener.accept()
            loop = SocketLoop(stream, device.node, device.board, device.clock, lambda: True)
            try:
                while loop.step():
                    idle.wait(0.001)
            finally:
                loop.close()

    with loopback(peer) as endpoint:
        args = [
            "--target",
            f"tcp:{endpoint.ip}:{endpoint.port}",
            "--thing",
            THING,
            "--link-key-file",
            str(key_file),
            "--read-ref",
            "temperature",
            "--read-ref",
            "contact",
        ]
        result = main(["doctor", *args])
        output = capsys.readouterr()
        assert result == 0 and "PASS  route/read" in output.out, output
        result = main(["conformance", "run", *args, "--json", "-"])
        output = capsys.readouterr()
        assert result == 0, output
        report = json.loads(output.out)
        assert report["target"] == "tcp" and report["evidence_grade"] == "simulated"
        assert {check["id"]: check["verdict"] for check in report["checks"]} == {
            "route/probe": "pass",
            "route/session": "pass",
            "route/describe": "pass",
            "route/read": "pass",
            "route/fixture": "skip",
        }


@pytest.mark.parametrize("command", [["doctor"], ["conformance", "run"]])
def test_tcp_cli_refuses_non_loopback_before_opening(
    command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*command, "--target", "tcp:192.0.2.1:5000"]) == 1
    assert "requires loopback unless --allow-non-loopback-tcp" in capsys.readouterr().err


def test_tcp_firmware_refuses_an_unpaired_node_even_with_a_pairing_window(tmp_path: Path) -> None:
    device = device_for(tmp_path, paired=False)
    assert device.node.window > device.clock()
    with (
        stream_pair() as (_, stream),
        pytest.raises(LinkLost, match="pair the node over serial"),
    ):
        SocketLoop(stream, device.node, device.board, device.clock, lambda: True)
    assert device.node.s is None


@pytest.mark.parametrize("cause", ["wifi", "eof"])
def test_tcp_firmware_loss_drives_a_scripted_output_off_and_latches(
    tmp_path: Path,
    cause: str,
) -> None:
    device = device_for(tmp_path, "c3-button-led")
    board = device.board
    assert isinstance(board, LightBoard)
    device.press()  # local latch reset
    device.press()  # distinct local confirmation
    board.drive("lamp", {"for_ms": 100})
    board.apply(device.clock() + 100)
    assert device.lit and ACTUATION not in device.node.latched

    wifi = True
    with stream_pair() as (client, stream):
        loop = SocketLoop(stream, device.node, board, device.clock, lambda: wifi)
        try:
            assert loop.step() and device.lit
            if cause == "wifi":
                wifi = False
            else:
                client.shutdown(socket.SHUT_WR)
                assert select.select([stream], [], [], 2)[0] == [stream]
            assert not loop.step()
            assert not device.lit and board.tripped and ACTUATION in device.node.latched
            wifi = True
            assert not loop.step() and not device.lit
        finally:
            loop.close()


MICROPYTHON_REPLAY = r"""
import select
import socket
import sys

assert sys.implementation.version[:2] == (1, 29)
sys.path.insert(0, ".")
from firmware.esp32.main import Firmware
from firmware.esp32.net import SocketStream

sys.path.append(sys.argv[1])
import replay

endpoint = socket.getaddrinfo("127.0.0.1", int(sys.argv[2]), 0, socket.SOCK_STREAM)[0][-1]
wire = socket.socket()
wire.connect(endpoint)
peer = socket.socket()
peer.connect(endpoint)
stream = SocketStream(wire)


class FixtureBoard(replay.Plant):
    def button_pressed(self):
        return False


class ThroughSocket:
    def __init__(self, node, clock):
        self.node = node
        self.poller = select.poll()
        self.poller.register(peer, select.POLLIN)
        self.firmware = Firmware(node, node.board, clock, self, self, stream.ready)

    def read(self, count):
        data = stream.read(count)
        self.received += len(data)
        return data

    def write(self, data):
        count = stream.write(data)
        self.sent += count
        return count

    def feed(self, data):
        self.received, self.sent = 0, 0
        while data:
            count = peer.send(data)
            data = data[count:]
            assert count
            while self.received < count:
                self.firmware.step()
            self.received -= count
        answer = b""
        while len(answer) < self.sent:
            assert self.poller.poll(2000)
            piece = peer.recv(self.sent - len(answer))
            assert piece
            answer += piece
        return [line + b"\n" for line in answer.split(b"\n")[:-1]]

    def __getattr__(self, name):
        return getattr(self.node, name)

    def __setattr__(self, name, value):
        if name == "seq":
            self.node.seq = value
        else:
            object.__setattr__(self, name, value)


class TcpReplay(replay.Replay):
    def reboot(self):
        super().reboot()
        self.node = ThroughSocket(self.node, self.clock)


# Test the raw stream adapter on the full fixture, including its serial-only
# pairing rows. The room-sensor SocketLoop above this layer rejects unpaired use.
replay.Plant = FixtureBoard
replay.Replay = TcpReplay
try:
    sys.exit(replay.main())
finally:
    stream.close()
    peer.close()
"""


def relay(listener: socket.socket) -> None:
    # MicroPython Unix lacks getsockname, so CPython owns the ephemeral listener.
    # The verifier and firmware each connect to it with a real loopback socket.
    wire, _ = listener.accept()
    with wire:
        verifier, _ = listener.accept()
        with verifier:
            peers = {wire: verifier, verifier: wire}
            for peer in peers:
                peer.settimeout(5)
            while ready := select.select(list(peers), [], [], 10)[0]:
                for peer in ready:
                    chunk = peer.recv(8192)
                    if not chunk:
                        return
                    peers[peer].sendall(chunk)
            raise TimeoutError("MicroPython replay stopped sending")


def test_micropython_esp32_loop_replays_serial_vectors_over_tcp(tmp_path: Path) -> None:
    binary = shutil.which("micropython") or shutil.which(
        str(Path.home() / ".local/bin/micropython")
    )
    if not binary:
        pytest.skip("MicroPython unix binary is missing")
    bundle = tmp_path / "bundle"
    prepared = subprocess.run(
        [sys.executable, str(SAMPLE / "bundle.py"), str(bundle), "--port", "scripted-port"],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    assert len(prepared.stdout.splitlines()) == 4
    config = json.loads((bundle / "esp32-build.json").read_text())
    assert config["board"] == "room-sensor"
    runner = tmp_path / "replay_tcp.py"
    runner.write_text(MICROPYTHON_REPLAY)
    with loopback(relay) as endpoint:
        result = subprocess.run(
            [binary, str(runner), str(REFERENCE), str(endpoint.port)],
            cwd=bundle,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    rows = [json.loads(line) for line in (VECTORS / "serial-nm05.jsonl").read_text().splitlines()]
    outputs = sum(row["dir"] == "<" for row in rows)
    assert f"{len(rows)}/{len(rows)} vector lines" in result.stdout
    assert f"{outputs}/{outputs} outputs verified, {outputs}/{outputs} semantic matches" in (
        result.stdout
    )
