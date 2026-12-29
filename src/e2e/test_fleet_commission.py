"""Commission two emulated USB boards, then run the exact reviewed samplers via mpremote."""

import json
import os
import pty
import shutil
import sys
import tty
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, boards
from neuromast.fleet.cli import main
from neuromast.fleet.schema import Obj
from tests.fleet.test_boards import MACHINE, TARGET

from .test_fleet_usb import DHT, device


def test_commission_to_first_usb_sample(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("mpremote")
    if sys.platform != "linux" or not shutil.which("micropython"):
        pytest.skip("use Linux with the MicroPython Unix port on PATH")
    home = tmp_path / "station"
    (tmp_path / "dht.py").write_text(DHT)
    identities = {"rp2": "1278563412785634", "esp32": "785634127856"}
    programs: dict[str, list[str]] = {"rp2": [], "esp32": []}
    stop = Event()

    def pins(source: str, platform: str) -> str:
        programs[platform].append(source)
        machine = MACHINE.replace(TARGET, identities[platform]).replace(
            "[300,900,20]", "[28000,27000,31000,23000,27800]"
        )
        return source.replace(boards.IDENTITY, machine + f"family = {platform!r}\n", 1)

    def serve(fd: int, kind: str) -> None:
        # First the explicit UID request, then the separate approved RAM program.
        for _ in range(2):
            device(fd, tmp_path, kind, False, stop, pins)

    tasks: list[Future[None]] = []
    ports: list[str] = []
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
        try:
            for kind in ("pico", "esp32"):
                master, slave = pty.openpty()
                stack.callback(os.close, master)
                stack.callback(os.close, slave)
                tty.setraw(slave)
                ports.append(os.ttyname(slave))
                tasks.append(pool.submit(serve, master, kind))
            discovery = boards.discover() | {"candidates": ports}
            args = [
                "--home",
                str(home),
                "commission",
                "--save",
                "--identify-dedicated",
                "probe",
                "pico",
                ports[0],
                "--identify-dedicated",
                "room",
                "esp32-c3",
                ports[1],
                "--adc",
                "probe",
                "soil",
                "28",
                "--digital",
                "probe",
                "button",
                "10",
                "--calibrate",
                "soil",
                "18000",
                "28000",
                "100",
                "--dht22",
                "room",
                "air",
                "4",
                "--above",
                "soil_dry_index",
                "75",
            ]
            with patch.object(boards, "discover", return_value=discovery):
                assert main(args) == 0
            report: Obj = json.loads(capsys.readouterr().out)
            rev = report["revision"]
            assert report["observed"]["uid"] == ["probe", "room"]
            assert report["observed"]["variants"] == {"room": "esp32-c3"}
            with Fleet(home) as owner:
                assert owner.preflight(rev)["next"] == "owner_review"
                with pytest.raises(PermissionError):
                    owner.deploy(rev)
                assert programs == {"rp2": [boards.PROBE], "esp32": [boards.PROBE]}
                reviewed = owner.review(rev, owner=True)["board_programs"]
                owner.authorize(rev, approve=True)
                first = owner.deploy(rev)
                assert first["outcome"] == "ok", first
                assert programs["rp2"] == [boards.PROBE, reviewed["probe"]]
                assert programs["esp32"] == [boards.PROBE, reviewed["room"]]
                facts = first["facts"]
                assert facts["soil"]["value"] == 27800 and facts["soil_dry_index"]["value"] == 98
                assert facts["above_limit"]["value"] and facts["button"]["value"]
                assert facts["air_temperature"]["value"] == 26
                assert facts["air_humidity"]["value"] == 51
                assert (tmp_path / "measurements").read_text() == "1"
                assert not (tmp_path / "main.py").exists()
                assert not owner.stop()["running"]
        finally:
            stop.set()
            for task in tasks:
                task.result(timeout=10)
