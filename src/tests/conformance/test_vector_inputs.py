"""Malformed or truncated vector files fail an input check that names the file and line."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from neuromast.cli import main
from neuromast.conformance.vectors import CASES, DEFAULT_VECTORS


def _copy(tmp_path: Path, name: str, change: Callable[[list[str]], list[str]]) -> Path:
    """Link the packaged vectors into `tmp_path`, with `name` rewritten line by line."""
    for path in DEFAULT_VECTORS.iterdir():
        if path.name != name:
            (tmp_path / path.name).symlink_to(path, target_is_directory=path.is_dir())
    lines = (DEFAULT_VECTORS / name).read_text().splitlines()
    (tmp_path / name).write_text("\n".join(change(lines)) + "\n")
    return tmp_path


def _set(number: int, field: str, value: object) -> Callable[[list[str]], list[str]]:
    def change(lines: list[str]) -> list[str]:
        row = json.loads(lines[number - 1])
        row[field] = value
        lines[number - 1] = json.dumps(row)
        return lines

    return change


def _first(lines: list[str]) -> list[str]:
    return lines[:1]


def _array(_: list[str]) -> list[str]:
    return ["[]"]


@pytest.mark.parametrize(
    ("name", "change", "named"),
    [
        pytest.param("serial-nm05.jsonl", _set(5, "at", "100000"), "line 5", id="at-string"),
        pytest.param("stdio-instrument.jsonl", _set(3, "json", 7), "line 3", id="json-number"),
        pytest.param("stdio-instrument.jsonl", _set(4, "json", "[]"), "line 4", id="json-array"),
        pytest.param("authority-nm05.jsonl", _set(2, "given", []), "line 2", id="given-list"),
        pytest.param(
            "tags-nm05.jsonl", _set(10, "preimage", "nm05 auth"), "line 10", id="tag-short"
        ),
        pytest.param("keys-nm05.json", _array, "keys-nm05.json", id="keys-list"),
        pytest.param("tags-nm05.jsonl", _first, "1 cases", id="tags-cut"),
        pytest.param("authority-nm05.jsonl", _first, "1 cases", id="auth-cut"),
    ],
)
def test_a_malformed_vector_file_fails_its_input_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    change: Callable[[list[str]], list[str]],
    named: str,
) -> None:
    vectors = _copy(tmp_path, name, change)
    assert main(["conformance", "run", "--vectors", str(vectors), "--json", "-"]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    checks = {check["id"]: check for check in json.loads(captured.out)["checks"]}
    detail = checks["vectors/input"]["detail"]
    assert checks["vectors/input"]["verdict"] == "fail"
    assert name in detail and named in detail


def test_the_expected_case_counts_match_the_packaged_vectors() -> None:
    for name, count in CASES.items():
        assert len((DEFAULT_VECTORS / f"{name}.jsonl").read_bytes().splitlines()) == count
