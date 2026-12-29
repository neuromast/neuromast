"""An acting rule's device command: one per occurrence, whatever the rule's id (GC-6).

Simulated only."""

import re
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal

from .rig import AGENT, Rig, record, rehearse
from .test_objectives import acting_proposal

CMD = re.compile(r"^[A-Za-z0-9_.:-]{1,48}$")  # the cmd pattern in methods.schema.json


def approved(rig: Rig, ident: str) -> None:
    proposal = acting_proposal() | {"id": ident}
    made: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
    assert "refused" not in made, made
    rehearse(rig, made["rule"])
    rig.service.put_approval(
        record("approval-rule.json") | {"subject": ident, "subject_digest": made["digest"]}
    )


def press(rig: Rig, times: int) -> None:
    for _ in range(times):
        rig.port.plant.button = True
        for _ in range(30):
            rig.advance(100)
            rig.gateway.tick()
        rig.port.plant.button = False
        for _ in range(30):  # past the rule's cooldown
            rig.advance(200)
            rig.gateway.tick()


def started(journal: Journal) -> list[tuple[str, str]]:
    """(occurrence, cmd) for each receipt the device accepted."""
    return [
        (e.body["occurrence"], e.body["cmd"])
        for e in journal.entries(kinds=("receipt",))
        if "refused" not in e.body
    ]


def test_a_long_id_or_a_space_acts_on_every_firing_like_a_short_one(tmp_path: Path) -> None:
    outcomes: dict[str, tuple[int, int, int, list[str]]] = {}
    for n, ident in enumerate(("rule:basil-button", "rule:" + "b" * 45, "rule:basil button")):
        (tmp_path / str(n)).mkdir()
        rig = Rig(tmp_path / str(n), own_account=False)
        approved(rig, ident)
        press(rig, 3)
        occurrences = rig.journal.entries(kinds=("occurrence",))
        receipts = rig.journal.entries(kinds=("receipt",))
        refused = [e.body["refused"]["field"] for e in receipts if "refused" in e.body]
        cmds = [cmd for _, cmd in started(rig.journal)]
        assert len(set(cmds)) == len(cmds) and all(CMD.match(c) for c in cmds)
        outcomes[ident] = (len(occurrences), len(cmds), rig.cable.writes, refused)
    first, *rest = outcomes.values()
    assert first[1] >= 3
    assert all(other == first for other in rest), outcomes


def test_the_same_occurrence_twice_starts_one_command_even_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, own_account=False)
    ident = "rule:" + "b" * 45
    approved(rig, ident)
    rig.gateway.tick()  # the console approval arms it
    rule: Any = record("rule-acting.json") | {"id": ident}
    grant = rig.gateway.grant(AGENT)
    assert grant is not None
    count = rig.journal.count

    def first_occurrence(kind: str, key: str | None = None, since_ms: int = 0) -> int:
        return 0 if kind == "occurrence" else count(kind, key, since_ms)

    monkeypatch.setattr(rig.journal, "count", first_occurrence)
    rig.gateway._act(rule, rule["effect"]["then"], grant)  # pyright: ignore[reportPrivateUsage]
    rig.advance(100)
    rig.gateway._act(rule, rule["effect"]["then"], grant)  # pyright: ignore[reportPrivateUsage]
    writes = rig.cable.writes
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.gateway.tick()
    rig.gateway._act(rule, rule["effect"]["then"], grant)  # pyright: ignore[reportPrivateUsage]
    assert rig.cable.writes == writes
    assert len({cmd for _, cmd in started(rig.journal)}) == 1
