"""`scripts/generate` converges in one run after a change to the draft data.

The test works on copies under `tmp_path`: it never touches `design/` or the generated files.
It needs `design/v0.5` beside `src/`, so it skips when `src/` stands alone.
"""

import importlib.util
import json
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SRC = Path(__file__).resolve().parents[1]
DESIGN = SRC.parent / "design" / "v0.5"
pytestmark = pytest.mark.skipif(not DESIGN.is_dir(), reason="no design/v0.5 beside src/")


def load_reference() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "reference_under_test", SRC / "scripts" / "reference.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(changed: dict[Path, bytes], stale: set[Path]) -> None:
    for path, data in changed.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for path in stale:
        path.unlink()


def test_one_run_converges_after_a_methods_schema_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = load_reference()
    design, data, pages = tmp_path / "design", tmp_path / "data", tmp_path / "reference"
    for folder in reference.COPIED:
        shutil.copytree(DESIGN / folder, design / folder)
        shutil.copytree(SRC / "neuromast" / "data" / folder, data / folder)
    shutil.copytree(SRC / "docs" / "reference", pages)
    methods = design / "schemas" / "methods.schema.json"
    old = "A detect reading: a model's claim. Always inferred."
    assert old in methods.read_text()
    methods.write_text(
        methods.read_text().replace(old, "A detect reading, CHANGED. Always inferred.")
    )

    def read_json(name: str) -> Any:
        return json.loads((data / name).read_text(encoding="utf-8"))

    monkeypatch.setattr(reference, "DESIGN", design)
    monkeypatch.setattr(reference, "DATA", data)
    monkeypatch.setattr(reference, "REFERENCE", pages)
    monkeypatch.setattr(reference, "read_json", read_json)

    changed, stale = reference.plan()
    assert data / "schemas" / "methods.schema.json" in changed
    assert pages / "device" / "read.md" in changed
    write(changed, stale)
    assert "CHANGED" in (pages / "device" / "read.md").read_text()
    assert reference.plan() == ({}, set())
