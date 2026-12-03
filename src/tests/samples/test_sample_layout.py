"""Enforce the common sample contract without requiring all board families."""

import json
import re
import shlex
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

from neuromast.data import read_json

SRC = Path(__file__).resolve().parents[2]
EXAMPLES = SRC / "examples"
FAMILIES = ("pico", "esp32", "jetson")
LABELS = {"simulated", "scripted", "real-run"}
CAPABILITIES = {item["type"]: item for item in read_json("registry/capabilities.json")["types"]}
FOLDERS = [
    folder
    for family in FAMILIES
    for folder in sorted((EXAMPLES / family).glob("*/"))
    if folder.is_dir() and not folder.name.startswith((".", "_"))
]
NUMBER = re.compile(r"\d")
RESULT_LABEL = re.compile(r"\b(simulated|scripted|real[- ]run|real)\b", re.IGNORECASE)
# A leading grade, optionally followed by more fields after "|" (kind, freshness).
GRADE_HEADER = re.compile(
    r"^(?:(?:label|evidence grade)\s*:?\s*)?(?:simulated|scripted|real[- ]run)\s*(?:\|.*)?$",
    re.I,
)


def local_file(folder: Path, name: str) -> Path:
    path = (folder / name).resolve()
    assert path.is_relative_to(folder) and path.is_file(), name
    return path


def has_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int | float):
        return True
    if isinstance(value, str):
        return NUMBER.search(value) is not None
    if isinstance(value, dict):
        return any(has_number(item) for item in cast(dict[str, object], value).values())
    if isinstance(value, list):
        return any(has_number(item) for item in cast(list[object], value))
    return False


def check_wiring(path: Path) -> None:
    wiring: Any = json.loads(path.read_text())
    board_verified: bool | None = None
    if isinstance(wiring, dict):
        record = cast(dict[str, Any], wiring)
        assert record.get("verified") is False, path
        board_verified = False
        wiring = record["pins"]
    assert isinstance(wiring, list) and wiring, path
    for pin in cast(list[dict[str, Any]], wiring):
        assert {"pin", "direction"} <= pin.keys(), pin
        assert pin.get("connects_to", pin.get("connection", pin.get("connects"))), pin
        assert any(key in pin for key in ("voltage", "voltage_v", "voltage_mv", "volts")), pin
        assert pin.get("verified", board_verified) is False, pin


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: str(p.relative_to(EXAMPLES)))
def test_sample_layout(folder: Path) -> None:
    readme = local_file(folder, "README.md").read_text()
    meta = tomllib.loads(local_file(folder, "sample.toml").read_text())
    assert meta["name"] == folder.name and meta["family"] == folder.parent.name
    assert meta["label"] in LABELS and isinstance(meta["shows"], str) and meta["shows"].strip()
    capabilities: list[str] = meta["capabilities"]
    assert isinstance(capabilities, list) and capabilities
    assert set(capabilities) <= CAPABILITIES.keys()
    assert type(meta["acts"]) is bool
    assert meta["acts"] == any(CAPABILITIES[cap]["output"] for cap in capabilities)

    command = shlex.split(meta["run"])
    assert command and not Path(command[0]).is_absolute()
    candidates = [SRC / arg for arg in command[1:]]
    if "-m" in command[:-1]:
        module = command[command.index("-m") + 1]
        candidates.append(SRC / (module.replace(".", "/") + ".py"))
    assert any(p.resolve().is_relative_to(folder) and p.is_file() for p in candidates), (
        "run must reference a script in its own sample folder"
    )
    output = local_file(folder, meta["output"])
    assert output.name == "output.txt"
    expected = output.read_text()
    assert expected.strip()
    assert f"<!-- include: {output.relative_to(SRC).as_posix()} -->" in readme
    # A leading grade applies to the whole output. Otherwise each numeric line needs a grade.
    lines = expected.strip().splitlines()
    assert GRADE_HEADER.fullmatch(lines[0]) or all(
        not NUMBER.search(line) or RESULT_LABEL.search(line) for line in lines
    )

    if folder.parent.name != "jetson":
        check_wiring(local_file(folder, "wiring.json"))

    named: list[str] = meta.get("results", [])
    assert isinstance(named, list)
    paths = {local_file(folder, name) for name in named}
    assert all(path.suffix == ".json" and path.name != "wiring.json" for path in paths)
    for file in folder.rglob("*.json"):
        if file.name == "wiring.json":
            continue
        value: Any = json.loads(file.read_text())
        is_result = file in paths or re.search(r"result|replay|output|fixture|benchmark", file.name)
        if is_result and (file in paths or has_number(value)):
            assert isinstance(value, dict) and cast(dict[str, Any], value).get("label") in LABELS, (
                file
            )
    assert readme.startswith("# ") and "llms.txt" in readme
