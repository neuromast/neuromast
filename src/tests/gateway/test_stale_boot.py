"""EXD-5: a stale `expect_boot` is refused naming that field, with the current boot as its bound.
Simulated only."""

from pathlib import Path
from typing import Any

from neuromast.gateway.records import errors

from .rig import AGENT, Rig


def test_a_stale_boot_is_refused_by_its_own_field(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    stale: Any = rig.gateway.request(AGENT, rig.ask("c1", 400) | {"expect_boot": "b0-old"})
    refused = stale["refused"]
    assert errors(refused, "refusal.schema.json") == []
    assert (refused["reason"], refused["retry"]) == ("stale_revision", "never")
    assert (refused["field"], refused["value"]) == ("expect_boot", "b0-old")
    assert refused["bound"] == rig.session.boot
    assert rig.cable.writes == 0


def test_a_stale_revision_with_the_current_boot_still_names_the_revision(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    stale: Any = rig.gateway.request(AGENT, rig.ask("c1", 400) | {"expect_rev": rig.link.rev + 1})
    refused = stale["refused"]
    assert (refused["field"], refused["value"]) == ("expect_rev", rig.link.rev + 1)
    assert refused["bound"] == rig.link.rev
