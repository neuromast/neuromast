"""Run each Pico client, profile route and built MicroPython bundle."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from examples.pico.check_route import check_route
from firmware.pico.deploy import build_bundle

SRC = Path(__file__).resolve().parents[2]
PICO = SRC / "examples/pico"
PROJECTS = {
    "enviro-monitor": "enviro-plus",
    "soil-watch": "picobricks-read-reduced",
    "led-pulse-with-stop": "bench-led",
    "oled-notice": "oled-notice",
    "keypad-status-board": "keypad-status-board",
}
SIMULATED_ONLY = ("light-loop",)
"""Samples with no firmware profile of their own yet, so no route check or bundle."""


@pytest.mark.parametrize("name", [*PROJECTS, *SIMULATED_ONLY])
def test_pico_mcp_sample(name: str) -> None:
    folder = PICO / name
    sample = tomllib.loads((folder / "sample.toml").read_text())
    command = shlex.split(sample["run"])
    assert command[:3] == ["uv", "run", "python"]
    result = subprocess.run(
        [sys.executable, *command[3:]],
        cwd=SRC,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == (folder / sample["output"]).read_text()


@pytest.mark.parametrize("name", PROJECTS)
def test_pico_conformance_route(name: str, tmp_path: Path) -> None:
    result = check_route(PROJECTS[name], tmp_path)
    assert result == json.loads((PICO / name / "conformance.json").read_text())
    assert result["checks"] == {
        "route/probe": "pass",
        "route/session": "pass",
        "route/describe": "pass",
        "route/read": "pass",
        "route/fixture": "skip",
    }


@pytest.mark.parametrize("name", PROJECTS)
def test_pico_flash_preview(name: str, tmp_path: Path) -> None:
    folder = PICO / name
    environment = os.environ | {
        "TMPDIR": str(tmp_path),
        "PICO_PORT": "/dev/verified-pico",
        "SOIL_ADC_GPIO": "28",
        "SOIL_OPEN_MAX": "128",
    }
    result = subprocess.run(
        ["sh", str(folder / "prepare.sh")],
        cwd=SRC,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    (bundle,) = tmp_path.glob("*/bundle")
    assert (
        result.stdout.replace(shlex.quote(str(bundle.resolve())), "/tmp/example-pico/bundle")
        == (folder / "flash.txt").read_text()
    )
    build = json.loads((bundle / "pico-build.json").read_text())
    assert build["board"] == PROJECTS[name]
    if name == "soil-watch":
        assert (build["soil_pin"], build["soil_open_max"]) == (28, 128)


@pytest.mark.parametrize("profile", PROJECTS.values())
def test_pico_bundle_and_vectors_under_micropython(profile: str, tmp_path: Path) -> None:
    binary = shutil.which("micropython") or shutil.which(
        str(Path.home() / ".local/bin/micropython")
    )
    if binary is None:
        pytest.skip("MicroPython Unix binary is missing")
    bundle = tmp_path / profile
    build_bundle(bundle, profile)
    script = SRC / "tests/micropython/replay.py"
    # Import the bundle first. The replay imports this cached Node even though it adds src
    # to sys.path for its fixtures. Golden serial bytes belong to the reference plant.
    smoke = (
        "import json, main; from neuromast.node import core; "
        "assert core.__file__.lstrip('./') == 'neuromast/node/core.py', core.__file__; "
        f"assert json.load(open('pico-build.json'))['board'] == {profile!r}; "
        "assert main.FileStorage('absent.json', True).load()['latched'] == ['actuation']; "
        f"path = {str(script)!r}; "
        "exec(open(path).read(), {'__file__': path, '__name__': '__main__'})"
    )
    result = subprocess.run(
        [binary, "-c", smoke], cwd=bundle, capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "semantic matches" in result.stdout
