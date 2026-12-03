"""Simulated ESP32 bundles on the MicroPython v1.29 Unix interpreter."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from firmware.esp32.boards import PROFILES
from firmware.esp32.deploy import build_bundle

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent / "micropython"


@pytest.fixture
def micropython() -> str:
    binary = shutil.which("micropython") or shutil.which(
        str(Path.home() / ".local/bin/micropython")
    )
    if not binary:
        pytest.skip("MicroPython unix binary is missing")
    return binary


@pytest.mark.parametrize("profile", PROFILES)
def test_built_esp32_profile_imports_in_micropython(
    micropython: str, tmp_path: Path, profile: str
) -> None:
    build_bundle(tmp_path / "bundle", profile)
    expected = [] if profile == "room-sensor" else ["actuation"]
    smoke = (
        "import sys; assert sys.implementation.version[:2] == (1, 29); "
        "from main import FileStorage, Firmware; "
        f"storage = FileStorage('state.json', {bool(expected)}); storage.save({{'boot': 1}}); "
        f"storage.save({{'boot': 2}}); assert storage.load().get('latched', []) == {expected!r}; "
        "assert storage.load()['boot'] == 2"
    )
    result = subprocess.run(
        [micropython, "-c", smoke],
        cwd=tmp_path / "bundle",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_esp32_loop_replays_the_same_serial_vectors_in_micropython(
    micropython: str, tmp_path: Path
) -> None:
    build_bundle(tmp_path / "bundle", "c3-button-led")
    runner = HERE / "mpy" / "replay_loop.txt"
    command = (
        "import sys; assert sys.implementation.version[:2] == (1, 29); "
        f"exec(open({str(runner)!r}).read()); sys.exit(main({str(REFERENCE)!r}))"
    )
    result = subprocess.run(
        [micropython, "-c", command],
        cwd=tmp_path / "bundle",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    with (REFERENCE.parent.parent / "neuromast/data/vectors/serial-nm05.jsonl").open() as vectors:
        rows = [json.loads(line) for line in vectors]
    outputs = sum(row["dir"] == "<" for row in rows)
    assert f"{len(rows)}/{len(rows)} vector lines" in result.stdout
    assert f"{outputs}/{outputs} outputs verified, {outputs}/{outputs} semantic matches" in (
        result.stdout
    )
