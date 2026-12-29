"""Telling the agent: wakes reserved first, storm collapse, `blind`, summaries and polling."""

from pathlib import Path
from typing import Any

from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors

from .rig import AGENT, BUTTON, READER, SOIL, Rig, record, regrant

ROUTE = "route:claude-code"


def quick(rig: Rig, **attention: Any) -> None:
    """Lower the grant's timing floors so a test can flicker a button."""
    floors = {"min_hold_ms": 0, "min_cooldown_ms": 0, "min_blanking_ms": 0} | attention
    rig.service.put_grant(regrant(record("grant.json"), **floors))


def watch(rig: Rig, ref: str = BUTTON, **changes: Any) -> str:
    """Propose, replay and arm one rule; return its id."""
    objective = record("objective-propose-call.json")["objective"] | {"rules": ["rule:watch"]}
    rule: dict[str, Any] = {
        "id": "rule:watch",
        "objective": "obj:basil",
        "author": AGENT,
        "label": "Button pressed",
        "inputs": [
            {"id": "b", "ref": ref, "kind": "measured", "producer": ref, "max_age_ms": 2000}
        ],
        "condition": {"input": "b", "op": "eq", "value": True},
        "hold_ms": 0,
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    } | changes
    rule = {k: v for k, v in rule.items() if v is not None}
    rig.gateway.tick()
    made = rig.gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )
    assert "refused" not in made, made
    tested: Any = rig.gateway.objective(AGENT, {"action": "test", "id": "rule:watch"})
    assert tested["replay"]["passed"], tested
    armed: Any = rig.gateway.objective(
        AGENT, {"action": "arm", "id": "rule:watch", "digest": tested["digest"]}
    )
    assert armed["state"] == "armed", armed
    return "rule:watch"


def flicker(rig: Rig, times: int) -> list[Any]:
    notes: list[Any] = []
    for n in range(times):
        rig.port.plant.button = n % 2 == 0
        rig.advance(1000)
        notes += rig.gateway.tick()
    return notes


def test_a_storm_gives_the_allowance_and_then_one_summary(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    notes = flicker(rig, 200)
    assert [n["kind"] for n in notes] == ["wake", "wake"]
    rig.advance(3_600_000)
    (summary,) = rig.gateway.tick()
    assert summary["kind"] == "summary"
    assert summary.get("counts") == {"fired": 0, "suppressed": 0, "collapsed": 98}
    for note in [*notes, summary]:
        assert errors(note, "note.schema.json") == []


def test_the_wake_budget_survives_a_restart(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    flicker(rig, 4)
    assert rig.gateway.attention.wakes_today(ROUTE) == 2
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    assert flicker(rig, 2) == []
    last = rig.journal.last("occurrence", "rule:watch")
    assert last is not None and last.body["state"] == "collapsed"


def test_a_rule_with_no_fresh_input_says_blind_once(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(
        rig,
        ref=SOIL,
        condition={"input": "b", "op": "gt", "value": 26100},
        inputs=[
            {"id": "b", "ref": SOIL, "kind": "measured", "producer": SOIL, "max_age_ms": 180000}
        ],
    )
    rig.port.plant.soil = None
    notes: list[Any] = []
    for _ in range(12):
        rig.advance(60_000)
        notes += rig.gateway.tick()
    assert [n["kind"] for n in notes] == ["blind"]
    assert errors(notes[0], "note.schema.json") == []


def test_a_scheduled_summary_says_what_happened(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(
        rig,
        condition=None,
        schedule={"every": "PT1H"},
        effect={"tell": {"level": "summary", "route": ROUTE, "evidence": "summary"}},
    )
    rig.advance(3_600_000)
    (summary,) = rig.gateway.tick()
    assert (summary["kind"], summary["origin"]) == ("summary", "schedule")
    assert errors(summary, "note.schema.json") == []


def test_a_sensor_wake_is_held_for_a_principal_that_is_not_purchase_isolated(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    (wake,) = flicker(rig, 1)
    assert rig.gateway.deliverable(AGENT, wake["id"])
    rig.service.put_grant(regrant(record("grant.json") | {"purchase_isolated": False}))
    assert not rig.gateway.deliverable(AGENT, wake["id"])
    rig.service.revoke("grants", "grant:claude-code-1")
    assert not rig.gateway.deliverable(AGENT, wake["id"])


def test_polling_recovers_a_note_and_a_retrieval_is_not_a_run(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    (wake,) = flicker(rig, 1)
    polled: Any = rig.gateway.notes(AGENT, "j0")
    assert [n["id"] for n in polled["notes"]] == [wake["id"]]
    rig.gateway.record_delivery(wake["id"], "sub:1", 1, "delivered")
    rig.gateway.record_run(wake["id"], None)
    log: Any = rig.gateway.observe(
        AGENT, {"mode": "log", "cursor": "j0", "kinds": ["retrieval", "run", "delivery"]}
    )
    assert [(e["kind"], e.get("state")) for e in log["entries"]] == [
        ("retrieval", None),
        ("delivery", "delivered"),
        ("run", "unknown"),
    ]
    assert errors(log, "tools/nm_observe.result.json") == []


def test_a_second_host_recovers_missed_notes_and_facts_by_cursor(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    rig.service.put_grant(regrant(record("grant-reader.json"), routes=[ROUTE]))
    cursor: Any = rig.gateway.observe(READER, {"mode": "snapshot"})
    watch(rig)
    (wake,) = flicker(rig, 1)
    changes: Any = rig.gateway.observe(READER, {"mode": "changes", "cursor": cursor["cursor"]})
    assert [n["id"] for n in changes["notes"]] == [wake["id"]]
    assert {f["fact"] for f in changes["facts"]} >= {"button", "soil_raw"}
    assert errors(changes, "tools/nm_observe.result.json") == []


def test_an_old_cursor_shows_no_note_outside_the_callers_routes_and_subjects(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    (wake,) = flicker(rig, 1)
    rig.gateway.notes(AGENT, "j0")
    rig.gateway.record_delivery(wake["id"], "sub:1", 1, "delivered")
    rig.gateway.record_run(wake["id"], None)
    changes: Any = rig.gateway.observe(READER, {"mode": "changes", "cursor": "j0"})
    log: Any = rig.gateway.observe(READER, {"mode": "log", "cursor": "j0"})
    assert changes["notes"] == [] and changes["facts"]
    for found in (changes, log):
        assert {e["kind"] for e in found["entries"]} <= {"receipt"}, found["entries"]
        assert errors(found, "tools/nm_observe.result.json") == []
    other = record("grant-reader.json") | {"subjects": ["bench"]}  # the route, not the subject
    rig.service.put_grant(regrant(other, routes=[ROUTE]))
    elsewhere: Any = rig.gateway.observe(READER, {"mode": "changes", "cursor": "j0"})
    assert elsewhere["notes"] == []
    rig.service.put_grant(regrant(record("grant-reader.json"), routes=[ROUTE]))
    allowed: Any = rig.gateway.observe(READER, {"mode": "log", "cursor": "j0"})
    assert [e["kind"] for e in allowed["entries"] if e["kind"] != "receipt"] == [
        "note",
        "delivery",
        "run",
    ]


def test_note_polling_and_delivery_show_no_note_about_another_subject(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    (wake,) = flicker(rig, 1)
    other = record("grant-reader.json") | {"subjects": ["bench"]}  # the route, not the subject
    rig.service.put_grant(regrant(other, routes=[ROUTE]))
    polled: Any = rig.gateway.notes(READER, "j0")
    assert polled["notes"] == []
    assert rig.gateway.deliverable(READER, wake["id"]) is False
    rig.service.put_grant(regrant(record("grant-reader.json"), routes=[ROUTE]))
    allowed: Any = rig.gateway.notes(READER, "j0")
    assert [n["id"] for n in allowed["notes"]] == [wake["id"]]


def test_a_cursor_cut_by_retention_gets_a_gap_and_a_snapshot(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    rig.advance(1000)
    rig.gateway.tick()
    rig.journal.prune(rig.journal.head())
    changes: Any = rig.gateway.observe(READER, {"mode": "changes", "cursor": "j1"})
    assert changes["gap"] is True and changes["facts"]
    assert errors(changes, "tools/nm_observe.result.json") == []


def test_the_poll_route_pages_and_filters_by_kind(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    quick(rig)
    watch(rig)
    empty: Any = rig.gateway.notes(AGENT, None)
    assert empty["notes"] == []
    wakes = flicker(rig, 3)
    first: Any = rig.gateway.notes(AGENT, "j0", limit=1)
    assert [n["id"] for n in first["notes"]] == [wakes[0]["id"]] and first["more"] is True
    rest: Any = rig.gateway.notes(AGENT, first["cursor"])
    assert [n["id"] for n in rest["notes"]] == [wakes[1]["id"]] and rest["more"] is False
    blind: Any = rig.gateway.notes(AGENT, "j0", kinds=("blind",))
    assert blind["notes"] == []


def test_poll_stops_after_one_extra_visible_note_and_only_logs_the_page(tmp_path: Path) -> None:
    from unittest.mock import patch

    from neuromast.gateway.attention import as_note

    rig = Rig(tmp_path)
    for n in range(1, 9):
        identifier = f"occ:test-{n}"
        note = {
            "kind": "summary" if n != 5 else "wake",
            "origin": "schedule",
            "at": "2026-11-22T19:00:01Z",
            "id": identifier,
            "subject": "bench" if n in (2, 7) else "basil",
            "objective": "obj:other" if n == 4 else "obj:basil",
        }
        envelope = {"note": note, "route": "route:other" if n in (1, 8) else ROUTE}
        rig.journal.append("note", envelope, key=identifier)
    with patch("neuromast.gateway.gateway.as_note", wraps=as_note) as converted:
        first: Any = rig.gateway.notes(AGENT, "j0", ("summary",), "obj:basil", 1)
        assert converted.call_count == 6
    assert [n["id"] for n in first["notes"]] == ["occ:test-3"]
    assert first["more"] and first["cursor"] == first["notes"][0]["cursor"]
    final: Any = rig.gateway.notes(AGENT, first["cursor"], ("summary",), "obj:basil", 1)
    assert [n["id"] for n in final["notes"]] == ["occ:test-6"]
    assert not final["more"] and final["cursor"] == f"j{rig.journal.head()}"
    retrieved = rig.journal.entries(kinds=("retrieval",), key=AGENT)
    assert [entry.body["notes"] for entry in retrieved] == [["occ:test-3"], ["occ:test-6"]]
    assert rig.journal.verify()
