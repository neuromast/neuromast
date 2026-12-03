"""Every story in examples/manifest.toml runs, asserts its result and prints its stated output."""

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import pytest

SRC = Path(__file__).resolve().parents[1]
EXAMPLES = SRC / "examples"
STORIES = cast(
    list[dict[str, str]], tomllib.loads((EXAMPLES / "manifest.toml").read_text())["story"]
)
LABELS = ("simulated", "scripted", "real-run")
MASKS = (
    (r"urn:nm:thing:[0-9a-f]{16}", "urn:nm:thing:<id>"),
    (r"\d+\.\d s old", "<age> s old"),
    (r"retry after \d+ ms", "retry after <n> ms"),
    (r"rcpt:\d+", "rcpt:<n>"),
    (r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", "<time>"),
    (r"Python \S+ on \S+", "Python <version> on <platform>"),
    (r"(?m)^(PASS  (?:neuromast|jsonschema|mcp)) \S+$", r"\1 <version>"),
    (r"\S*/pico-bundle", "<scratch>/pico-bundle"),
)
"""What changes from run to run: thing ids, ages, receipts, times, versions and scratch paths."""


def masked(text: str) -> str:
    """The text with each varying part replaced by a stand-in."""
    for pattern, stand_in in MASKS:
        text = re.sub(pattern, stand_in, text)
    return text


def test_the_manifest_holds_only_stories_recipes_and_showcases() -> None:
    # tests/test_recipes.py checks the [[recipe]] and [[showcase]] tables against their pages.
    tables = tomllib.loads((EXAMPLES / "manifest.toml").read_text())
    assert set(tables) == {"story", "recipe", "showcase"}


def test_every_story_folder_is_in_the_manifest() -> None:
    stories = (EXAMPLES / "stories").iterdir()
    folders = sorted(p.name for p in stories if p.is_dir() and not p.name.startswith((".", "_")))
    assert sorted(story["name"] for story in STORIES) == folders


@pytest.mark.parametrize("story", STORIES, ids=[story["name"] for story in STORIES])
def test_the_story_runs_and_asserts(story: dict[str, str], tmp_path: Path) -> None:
    folder = EXAMPLES / "stories" / story["name"]
    assert story["label"] in LABELS and story["shows"]
    assert (folder / "README.md").is_file()
    run = folder / story["run"]
    shell = ["bash", "-euo", "pipefail"]
    command = [sys.executable, str(run)] if run.suffix == ".py" else [*shell, str(run)]
    scratch = os.environ | {"HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    done = subprocess.run(
        command, cwd=SRC, env=scratch, capture_output=True, text=True, timeout=180, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    if "output" in story:
        assert masked(done.stdout) == masked((folder / story["output"]).read_text())


def test_the_setup_skill_script_reads_a_fresh_simulated_fact(tmp_path: Path) -> None:
    script = SRC / "skills" / "setting-up-a-neuromast-device" / "scripts" / "first_reading.py"
    scratch = os.environ | {"HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, str(script)],
        cwd=SRC,
        env=scratch,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    fact = r"(?m)^FACT  soil_raw \d+ \(no unit\), .* measured, fresh, simulated, from urn:nm:thing:"
    assert re.search(fact, done.stdout)
