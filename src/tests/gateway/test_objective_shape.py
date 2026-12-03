"""A malformed objective is refused at propose and never stops the loop (GC-1). Simulated only."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors

from .rig import AGENT, Rig, record

BAD_ITEMS: list[dict[str, Any]] = [
    {"fact": "trend", "builder": "window@1", "params": {}},
    {"fact": "trend", "builder": "window@1"},
    {"fact": "trend", "builder": "window@1", "params": {"span_s": "x", "of": "soil_raw"}},
    {"fact": "trend", "builder": "window@1", "params": {"span_s": 0, "of": "soil_raw"}},
    {"fact": "trend", "builder": "window@1", "params": {"span_s": True, "of": "soil_raw"}},
    {"fact": "trend", "builder": "window@1", "params": {"span_s": 60, "of": 7}},
    {"fact": "copy", "builder": "last@1", "params": {"of": 7}},
    {"fact": "copy", "builder": "calibrate@1", "params": {"of": ["basil/soil_raw"]}},
]
RAISING = [BAD_ITEMS[i] for i in (0, 1, 2, 6, 7)]  # the shapes that raised out of a tick


def call(items: list[dict[str, Any]], sources: list[str] | None = None) -> dict[str, Any]:
    made = record("objective-propose-call.json")
    made["objective"] |= {"maintain": items, "rules": []}
    if sources is not None:
        made["objective"]["sources"] = sources
    made["rules"] = []
    return made


@pytest.mark.parametrize("item", BAD_ITEMS)
def test_a_malformed_builder_item_is_refused_before_anything_is_saved(
    tmp_path: Path, item: dict[str, Any]
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    made: Any = rig.gateway.objective(AGENT, call([item]))
    assert made["refused"]["field"] == "maintain", made
    assert errors(made["refused"], "refusal.schema.json") == []
    assert rig.journal.last("objective", "obj:basil") is None


@pytest.mark.parametrize("builder", ["last@1", "calibrate@1"])
def test_a_copying_builder_needs_a_source(tmp_path: Path, builder: str) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    made: Any = rig.gateway.objective(AGENT, call([{"fact": "c", "builder": builder}], []))
    assert made["refused"]["field"] == "maintain", made
    assert rig.journal.last("objective", "obj:basil") is None


def test_a_window_may_follow_an_earlier_item_or_name_its_fact(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    items = [
        {"fact": "copy", "builder": "last@1"},
        {"fact": "trend", "builder": "window@1", "params": {"span_s": 60}},
        {"fact": "raw_trend", "builder": "window@1", "params": {"span_s": 60, "of": "soil_raw"}},
    ]
    made: Any = rig.gateway.objective(AGENT, call(items))
    assert "refused" not in made, made


@pytest.mark.parametrize("item", RAISING)
def test_an_active_malformed_objective_from_the_journal_does_not_stop_the_loop(
    tmp_path: Path, item: dict[str, Any]
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    objective = record("objective.json") | {"maintain": [item], "state": "active"}
    rig.journal.append("objective", objective, key=str(objective["id"]))
    rig.advance(1000)
    rig.gateway.tick()
    last = rig.journal.last("objective", str(objective["id"]))
    assert last is not None and last.body["state"] == "paused"
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    for _ in range(2):
        rig.advance(1000)
        rig.gateway.tick()


def test_an_objective_with_no_sources_from_the_journal_does_not_stop_the_loop(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    objective = record("objective.json") | {
        "sources": [],
        "maintain": [{"fact": "copy", "builder": "last@1"}],
        "state": "active",
    }
    rig.journal.append("objective", objective, key=str(objective["id"]))
    rig.advance(1000)
    rig.gateway.tick()
    last = rig.journal.last("objective", str(objective["id"]))
    assert last is not None and last.body["state"] == "paused"
