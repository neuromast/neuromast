"""`describe what=objective` shows an objective only to its author or a grant on its subjects
(GC-3b). Simulated only."""

from pathlib import Path
from typing import Any

from neuromast.gateway.records import record_digest

from .rig import AGENT, Rig, record

OTHER = "agent:other-1"


def test_an_objective_on_other_subjects_is_not_described(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant = record("grant-reader.json") | {
        "id": "grant:other-1",
        "principal": OTHER,
        "subjects": ["fern"],
    }
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.gateway.tick()
    rig.gateway.objective(AGENT, record("objective-propose-call.json"))
    theirs: Any = rig.gateway.describe(OTHER, {"what": "objective", "id": "obj:basil"})
    unknown: Any = rig.gateway.describe(OTHER, {"what": "objective", "id": "obj:none"})
    assert "objective" not in theirs and "rules" not in theirs
    assert set(theirs) == set(unknown)
    mine: Any = rig.gateway.describe(AGENT, {"what": "objective", "id": "obj:basil"})
    assert mine["objective"]["author"] == AGENT and mine["rules"]
