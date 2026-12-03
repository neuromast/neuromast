"""An objective builds facts only from sources on the grant's subjects (GC-4). Simulated only."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.records import errors

from ..support import THING
from .rig import AGENT, SOIL, Rig, record

COVER = f"{THING}/cover"  # the simulator's cover property serves the subject `bench`


def call(sources: list[str], items: list[dict[str, Any]]) -> dict[str, Any]:
    made = record("objective-propose-call.json")
    made["objective"] |= {"sources": sources, "maintain": items, "rules": []}
    made["rules"] = []
    return made


@pytest.mark.parametrize(
    ("sources", "items", "field"),
    [
        ([COVER], [{"fact": "copy", "builder": "last@1"}], "objective.sources"),
        ([SOIL, "bench/cover"], [{"fact": "copy", "builder": "last@1"}], "objective.sources"),
        (["urn:nm:thing:0000000000000000/soil_raw"], [], "objective.sources"),
        (
            [SOIL],
            [{"fact": "c", "builder": "last@1", "params": {"of": COVER}}],
            "maintain.params.of",
        ),
        (
            [SOIL],
            [{"fact": "c", "builder": "calibrate@1", "params": {"of": "fern/x"}}],
            "maintain.params.of",
        ),
    ],
)
def test_a_source_outside_the_grant_is_refused(
    tmp_path: Path, sources: list[str], items: list[dict[str, Any]], field: str
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    made: Any = rig.gateway.objective(AGENT, call(sources, items))
    assert (made["refused"]["reason"], made["refused"]["field"]) == ("denied", field), made
    assert errors(made["refused"], "refusal.schema.json") == []
    assert rig.journal.last("objective", "obj:basil") is None


def test_sources_on_the_grant_are_accepted(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    items = [
        {"fact": "copy", "builder": "last@1"},
        {"fact": "index", "builder": "calibrate@1", "params": {"of": "basil/soil_raw"}},
    ]
    made: Any = rig.gateway.objective(AGENT, call([SOIL], items))
    assert "refused" not in made, made
