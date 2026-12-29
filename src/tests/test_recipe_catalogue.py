"""Check the installed, non-executable recipe data against the registry and wiring sheets."""

import json
import shutil
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from scripts.recipe_catalogue import render
from tests import schemas

SRC = Path(__file__).resolve().parents[1]
MANIFEST = Path("examples/manifest.toml")
REGISTRY: list[dict[str, Any]] = tomllib.loads((SRC / MANIFEST).read_text())["recipe"]
CURRENT = {f"recipe:{row['slug']}": row for row in REGISTRY if row["status"] == "current"}
PACKAGED = files("neuromast").joinpath("recipes.json").read_bytes()
CATALOGUE: dict[str, Any] = json.loads(PACKAGED)
SCHEMA = "tools/nm_describe.result.json"
CARD = {"site": "test", "journal_rev": 0}


def test_recipe_views_follow_the_registry_and_fit_the_packaged_schema() -> None:
    assert render(SRC) == PACKAGED
    summaries = CATALOGUE["recipes"]
    assert schemas.errors(CARD | {"recipes": summaries}, SCHEMA) == []
    assert [item["id"] for item in summaries] == list(CURRENT) == list(CATALOGUE["details"])
    for summary in summaries:
        key = summary["id"]
        registered = CURRENT[key]
        detail = CATALOGUE["details"][key]
        assert schemas.errors(CARD | {"recipe": detail}, SCHEMA) == []
        assert detail["id"] == key and detail["title"] == summary["title"] == registered["title"]
        assert registered["summary"] in summary["summary"]
        assert summary["summary"].startswith("Simulated exercise.")
        assert "Bench verification pending" in summary["summary"]
        assert summary["platforms"] == registered["platforms"]


@pytest.mark.parametrize("key", list(CURRENT))
def test_recipe_details_are_simulated_data_with_no_permission_to_act(key: str) -> None:
    row = CURRENT[key]
    detail = CATALOGUE["details"][key]
    template = detail["objective_template"]
    assert template["access"] == row["access"]
    assert template["evidence"] == row["evidence"] == "simulated"
    assert template["hardware_verified"] is False and template["executable"] is False
    assert detail["permitted_effects"] == []
    assert template["words"] and "grants no permissions" in " ".join(template["conditions"])
    assert template["page"] == f"docs/recipes/{row['slug']}.md"
    assert (SRC / template["page"]).read_text().splitlines()[0] == "# " + detail["title"]
    assert template["bench_card"] == row["bench_card"]
    assert detail["steps"] and all(step.endswith(".") for step in detail["steps"])
    text = json.dumps(detail)
    for command in ("mpremote", "uv run", "nm_request", "--token-file", "nm:run", "```"):
        assert command not in text
    if row["access"] == "acting":
        conditions = " ".join(template["conditions"])
        assert "owner approval" in conditions and "physical series stop" in conditions
        assert "unverified" in conditions and "independent witness" in conditions


@pytest.mark.parametrize("key", list(CURRENT))
def test_all_candidate_pins_and_voltages_come_from_the_correct_profile(key: str) -> None:
    detail = CATALOGUE["details"][key]
    template = detail["objective_template"]
    source = Path(template["wiring"])
    if key == "recipe:lose-a-reply":
        # This story uses the stop rig in bench card 04 and has no wiring sheet of its own.
        assert source == Path("examples/pico/led-pulse-with-stop/wiring.json")
    else:
        assert source.parent.relative_to("examples").as_posix() in CURRENT[key]["samples"]
    wiring = json.loads((SRC / source).read_bytes())
    assert template["wiring_evidence"] == wiring["label"] == "scripted"
    assert wiring["verified"] is False
    for pin, candidate in zip(detail["pins"], wiring["pins"], strict=True):
        assert pin["signal"] == candidate["connects_to"]
        assert pin["pin"] == candidate["pin"]
        assert pin["voltage"] == f"{candidate['voltage_v']:g} V"
        assert candidate["verified"] is False and candidate["direction"] in pin["note"]
        assert "Scripted" in pin["note"] and "Unverified" in pin["note"]
    if source.parent.name == "soil-watch":
        assert [pin["pin"] for pin in detail["pins"]] == ["GP28", "GP10", "3V3 OUT", "GND"]
        assert "did not reach GP28" in " ".join(template["conditions"])
    if source.parent.name == "light-loop":
        assert "fixed controller" in " ".join(template["conditions"])


@pytest.fixture
def sources(tmp_path: Path) -> Path:
    """A standalone copy of the generator inputs, with no draft design or vector fixtures."""
    paths = {MANIFEST}
    for detail in CATALOGUE["details"].values():
        template = detail["objective_template"]
        paths.update(Path(template[name]) for name in ("page", "bench_card", "wiring"))
    for path in paths:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC / path, tmp_path / path)
    return tmp_path


def test_regeneration_tracks_wiring_and_ignores_page_commands(sources: Path) -> None:
    page = sources / "docs/recipes/soil-unplug.md"
    with page.open("a") as stream:
        stream.write("\n```sh\nexample-owner-command\n```\n")
    assert render(sources) == PACKAGED
    path = sources / "examples/pico/soil-watch/wiring.json"
    sheet = json.loads(path.read_bytes())
    sheet["pins"][0]["connects_to"] = "Revised scripted signal description"
    path.write_text(json.dumps(sheet))
    updated = json.loads(render(sources))["details"]
    for slug in ("soil-unplug", "parts-to-paired-device"):
        assert updated["recipe:" + slug]["pins"][0]["signal"] == sheet["pins"][0]["connects_to"]


def test_new_evidence_requires_review_before_relabelling_an_exercise(sources: Path) -> None:
    path = sources / "examples/pico/soil-watch/wiring.json"
    sheet = json.loads(path.read_bytes())
    sheet["pins"][0]["verified"] = True
    path.write_text(json.dumps(sheet))
    with pytest.raises(ValueError, match="wiring evidence"):
        render(sources)
    manifest = sources / MANIFEST
    manifest.write_text(manifest.read_text().replace('evidence = "simulated"', 'evidence = "real"'))
    with pytest.raises(ValueError, match="recipe evidence"):
        render(sources)
