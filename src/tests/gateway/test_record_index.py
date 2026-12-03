"""The gateway's index of objectives and rules answers as a journal scan does, without
re-reading the journal for each rule in a proposal (SEC-2). Simulated only."""

import copy
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Entry, Journal

from .rig import AGENT, Rig, record
from .test_attention import quick


def scan(journal: Journal, kind: str) -> list[tuple[str | None, dict[str, Any]]]:
    """What the gateway answered before it kept an index: the latest body by key."""
    return list({e.key: e.body for e in journal.entries(kinds=(kind,))}.items())


def agrees(gateway: Gateway, journal: Journal) -> None:
    objectives = gateway._objectives()  # pyright: ignore[reportPrivateUsage]
    rules = gateway._rules()  # pyright: ignore[reportPrivateUsage]
    assert list(objectives.items()) == scan(journal, "objective")
    assert list(rules.items()) == scan(journal, "rule")
    for ident, body in [*objectives.items(), *rules.items()]:
        assert gateway._revision(ident) == body["revision"] + 1  # pyright: ignore[reportPrivateUsage]
    armed = sum(
        1 for _, r in scan(journal, "rule") if r["author"] == AGENT and r["state"] == "armed"
    )
    assert gateway._armed_count(AGENT) == armed  # pyright: ignore[reportPrivateUsage]


def proposal(n: int, first: int = 0, objective: str = "obj:basil") -> dict[str, Any]:
    call = record("objective-propose-call.json")
    call["objective"]["id"] = objective
    template = call["rules"][0]
    call["rules"] = [
        copy.deepcopy(template) | {"id": f"rule:x{i}", "objective": objective}
        for i in range(first, first + n)
    ]
    call["objective"]["rules"] = [r["id"] for r in call["rules"]]
    return call


def test_the_index_agrees_with_a_scan_through_changes_rollbacks_and_a_restart(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    rig.gateway.tick()
    agrees(rig.gateway, rig.journal)
    made: Any = rig.gateway.objective(AGENT, proposal(3))
    assert "refused" not in made, made
    agrees(rig.gateway, rig.journal)
    obj = {"action": "arm", "id": "obj:basil", "digest": made["objective"]["digest"]}
    rig.gateway.objective(AGENT, obj)
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:x1"})
    rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:x1", "digest": made["rules"][1]["digest"]}
    )
    rig.gateway.objective(AGENT, {"action": "pause", "id": "rule:x2"})
    rig.gateway.objective(AGENT, {"action": "pause", "id": "obj:basil"})
    agrees(rig.gateway, rig.journal)
    again: Any = rig.gateway.objective(AGENT, proposal(2, first=2))  # new revisions
    assert again["rules"][0]["revision"] == 2
    agrees(rig.gateway, rig.journal)
    # A record written straight to the journal, as setup does when it suspends rules.
    rule = rig.gateway._rules()["rule:x0"]  # pyright: ignore[reportPrivateUsage]
    rig.journal.append("rule", rule | {"state": "suspended"}, key="rule:x0")
    agrees(rig.gateway, rig.journal)
    # A batch rolled back after the index read inside it, then a different entry at its place.
    with pytest.raises(RuntimeError), rig.journal.transaction():
        rig.gateway.objective(AGENT, proposal(1, first=7, objective="obj:gone"))
        agrees(rig.gateway, rig.journal)
        raise RuntimeError("roll back")
    assert "obj:gone" not in rig.gateway._objectives()  # pyright: ignore[reportPrivateUsage]
    rig.journal.append("note_seen", {"x": 1})
    agrees(rig.gateway, rig.journal)
    rig.advance(1000)
    rig.gateway.tick()
    agrees(rig.gateway, rig.journal)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    agrees(rig.gateway, rig.journal)
    rig.gateway.objective(AGENT, {"action": "retire", "id": "rule:x3"})
    agrees(rig.gateway, rig.journal)


def record_reads(journal: Journal, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the objective and rule entries read back from the journal."""
    read = [0]
    entries = journal.entries

    def counted(
        after: int = 0, upto: int | None = None, kinds: Sequence[str] = (), key: str | None = None
    ) -> list[Entry]:
        found = entries(after, upto, kinds, key)
        read[0] += sum(1 for e in found if e.kind in ("objective", "rule"))
        return found

    monkeypatch.setattr(journal, "entries", counted)
    return read


def test_a_large_proposal_reads_no_more_of_the_journal_when_more_is_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[int] = []
    for stored in (0, 400):
        (tmp_path / str(stored)).mkdir()
        rig = Rig(tmp_path / str(stored))
        rig.gateway.tick()
        if stored:
            made: Any = rig.gateway.objective(AGENT, proposal(stored, objective="obj:old"))
            assert "refused" not in made
        rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
        rig.gateway._rules()  # pyright: ignore[reportPrivateUsage]  # the index is built once
        read = record_reads(rig.journal, monkeypatch)
        made = rig.gateway.objective(AGENT, proposal(200, first=1000))
        assert "refused" not in made
        reads.append(read[0])
    # A few reads for each record the proposal saves, however many are already stored.
    assert reads[0] <= 4 * 201, reads
    assert reads[1] - reads[0] <= 10, reads
