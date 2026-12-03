"""An agent never holds an injurious output, and no direct step on one is signed (SP §7.3)."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.records import record_digest

from .rig import AGENT, THING, Rig, installed, record
from .test_authority import begin, challenge


def injurious(rig: Rig, ref: str, args: dict[str, Any]) -> dict[str, Any]:
    """Install `ref` as injurious, grant it up to injurious with holds, confirm presence."""
    thing = installed()
    thing["actions"][ref]["nm:site"]["class"] = "injurious"
    rig.service.put_thing(thing)
    target = f"{THING}/{ref}"
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"] = [e for e in grant["effects"] if e["target"] != target]
    grant["effects"].append(
        {
            "target": target,
            "budget_key": thing["actions"][ref]["nm:site"]["budget_key"],
            "class_max": "injurious",
            "holds": True,
            "max_starts_per_day": 10,
            "max_total": {"on_ms_per_day": 60000},
        }
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, target)
    rig.authority.seen(AGENT)
    request = {"principal": AGENT, "target": target, "cmd": "i1", "origin": "direct"}
    return request | {"args": args}


@pytest.mark.parametrize(
    ("ref", "args"), [("dimmer", {"level_pct": 20}), ("lamp", {"for_ms": 400})]
)
def test_no_direct_request_on_an_injurious_output_is_signed(
    tmp_path: Path, ref: str, args: dict[str, Any]
) -> None:
    rig = Rig(tmp_path)
    request = injurious(rig, ref, args)
    asked = rig.authority.begin(request)
    if "refused" not in asked:  # it must not be signed either
        asked = rig.authority.sign("i1", challenge(rig, asked))
    assert asked["refused"]["field"] == "class", asked
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 0


def test_a_reinstated_grant_does_not_revive_its_old_armed_window(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert "refused" not in begin(rig, "c1")  # the window approval works before
    assert rig.service.revoke("grants", "grant:claude-code-1") == "complete"
    grant: dict[str, Any] = record("grant.json")
    grant["revision"] += 1
    rig.service.set_console_grant(grant | {"digest": record_digest(grant)})
    asked = begin(rig, "c2")
    assert asked["refused"]["field"] == "armed.approval", asked  # a new gesture is needed
