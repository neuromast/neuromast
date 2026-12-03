"""Run every simulated example and check its real serial diagnostic path over a PTY."""

import json
import os
import select
import shlex
import subprocess
import sys
import tomllib
import tty
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from examples.esp32.simulation import Device
from firmware.esp32.boards import PROFILES
from firmware.esp32.deploy import build_bundle
from neuromast.bookcase.owner import PairPort
from neuromast.cli import main
from neuromast.conformance.transport import Target, open_target
from neuromast.contract.canonical import digest
from neuromast.gateway.authority import Service
from tests.support import LINK, SECRET, THING

SRC = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("profile", PROFILES)
def test_esp32_sample_mcp_output(profile: str) -> None:
    folder = SRC / "examples" / "esp32" / profile
    sample = tomllib.loads((folder / "sample.toml").read_text())
    command = shlex.split(sample["run"])
    assert command == ["uv", "run", "python", f"examples/esp32/{profile}/client.py"]
    result = subprocess.run(
        [sys.executable, command[-1]],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not result.stderr
    assert result.stdout == (folder / sample["output"]).read_text()


@pytest.mark.parametrize("profile", PROFILES)
def test_esp32_profile_conformance_read_route(
    profile: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = tmp_path / "bundle"
    fw = build_bundle(bundle, profile)
    manifest = (bundle / "manifest.json").read_bytes()
    device = Device(profile, manifest, fw)
    device.press()
    maker = json.loads(manifest)
    refs = list(maker["properties"])
    master, slave = os.openpty()
    stop = Event()

    def serial_loop() -> None:
        while not stop.is_set():
            if select.select([master], [], [], 0.05)[0]:
                data = os.read(master, 4096)
                if not data:
                    return
                device.write(data)
                reply = device.read()
                if reply:
                    # Small frames fit in the local PTY buffer. Fail on a short write.
                    assert os.write(master, reply) == len(reply)

    try:
        tty.setraw(slave)
        route = f"serial:{os.ttyname(slave)}"
        target = Target.parse(route)
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(serial_loop)
            try:
                with (
                    closing(Service(":memory:", device.clock, rand=lambda _: SECRET)) as authority,
                    open_target(target) as port,
                ):
                    instance = authority.pair(
                        PairPort(port), maker["version"]["model"], fw, digest(manifest)
                    )
                assert instance == THING
                # This is the public simulated vector key, written only to pytest's temp directory.
                key_file = tmp_path / "sim-vector-key"
                key_file.write_text(LINK.hex() + "\n")
                result = main(
                    [
                        "conformance",
                        "run",
                        "--target",
                        route,
                        "--thing",
                        instance,
                        "--link-key-file",
                        str(key_file),
                        "--evidence-grade",
                        "simulated",
                        "--json",
                        "-",
                    ]
                    + [argument for ref in refs for argument in ("--read-ref", ref)]
                )
                assert result == 0, capsys.readouterr()
                report = json.loads(capsys.readouterr().out)
                assert report["evidence_grade"] == "simulated"
                assert {row["id"]: row["verdict"] for row in report["checks"]} == {
                    "route/probe": "pass",
                    "route/session": "pass",
                    "route/describe": "pass",
                    "route/read": "pass",
                    "route/fixture": "skip",
                }
            finally:
                stop.set()
            future.result(timeout=2)
    finally:
        os.close(master)
        os.close(slave)
