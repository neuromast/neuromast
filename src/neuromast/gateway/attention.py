"""Telling the agent: notes, wake budgets reserved before dispatch, storm collapse and `blind`."""

from collections.abc import Callable, Sequence
from typing import Any, cast

from .journal import Entry, Journal
from .records import Counts, Grant, Note, NoteFact, NoteKind, Origin, Rule
from .rules import Step
from .times import DAY_MS, HOUR_MS, Clock, iso, parse_duration

ALLOWANCE = "wake"
RESERVE = "reserve"


class Attention:
    """Writes each occurrence once and each note once; budgets are journal entries, so survive."""

    def __init__(
        self,
        journal: Journal,
        clock: Clock,
        routes: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.journal = journal
        self.clock = clock
        self.routes = routes

    def occurrence(
        self, rule: Rule, grant: Grant, step: Step, subject: str | None, facts: list[NoteFact]
    ) -> Note | None:
        """Record one firing; a wake spends the route's allowance first, or collapses."""
        rule_id = rule["id"]
        tell = rule["effect"].get("tell")
        route = tell.get("route", grant["route"]) if tell else grant["route"]
        n = self.journal.count("occurrence", rule_id) + 1
        occ = f"occ:{rule_id.removeprefix('rule:')}-{n:04d}"
        record: dict[str, Any] = {"id": occ, "rule": rule_id, "route": route}
        record["objective"] = rule.get("objective")
        if step == "suppress" or tell is None or tell["level"] != "wake":
            state = "suppressed" if step == "suppress" else "fired"
            self.journal.append("occurrence", record | {"state": state}, key=rule_id)
            return None
        registered = self.route(route)
        if self.routes is not None and (
            registered is None
            or registered["delivery"] == "read"
            or not registered["purchase_isolated"]
            or not grant["purchase_isolated"]
        ):
            self.journal.append("occurrence", record | {"state": "suppressed"}, key=rule_id)
            return None
        pool = RESERVE if rule.get("pinned") else ALLOWANCE
        if not self._room(grant, route, pool):
            self._open_collapse(grant, route)
            self.journal.append("occurrence", record | {"state": "collapsed"}, key=rule_id)
            return None
        self.journal.append(pool, {"route": route, "occurrence": occ}, key=self._account(route))
        counts = Counts(fired=1, suppressed=0, collapsed=0)
        note = self._note(occ, "wake", "sensor", route, rule, subject, facts, counts)
        self.journal.append("occurrence", record | {"state": "fired", "note": occ}, key=rule_id)
        return note

    def blind(
        self, rule: Rule, grant: Grant, last_usable_ms: int, subject: str | None
    ) -> Note | None:
        """Say `blind` once when no input has been usable for the grant's `blind_after_s`."""
        rule_id = rule["id"]
        last = self.journal.last("blind", rule_id)
        now = self.clock()
        if now - last_usable_ms < grant["attention"]["blind_after_s"] * 1000:
            if last is not None and last.body["state"] == "on":
                self.journal.append("blind", {"state": "off"}, key=rule_id)
            return None
        if last is not None and last.body["state"] == "on":
            return None
        if not self._room(grant, grant["route"], RESERVE):
            return None  # never silence (§5.5): stays off, so a later tick tries again
        self.journal.append("blind", {"state": "on"}, key=rule_id)
        occ = f"occ:{rule_id.removeprefix('rule:')}-blind-{self.journal.count('blind', rule_id)}"
        self.journal.append(
            RESERVE, {"route": grant["route"], "occurrence": occ}, key=self._account(grant["route"])
        )
        return self._note(occ, "blind", "system", grant["route"], rule, subject, [], None)

    def summarize(self, rule: Rule, grant: Grant, facts: list[NoteFact]) -> Note | None:
        """A scheduled summary when its period has passed: changes and counts since the last."""
        schedule = rule.get("schedule")
        if schedule is None:
            return None
        rule_id = rule["id"]
        last = self.journal.last("summary_run", rule_id)
        armed = self.journal.last("rule", rule_id)
        start = last.at if last else (armed.at if armed else 0)
        if self.clock() - start < parse_duration(schedule["every"]):
            return None
        after = last.rev if last else (armed.rev if armed else 0)
        counts = self._counts(
            self.journal.entries(after, kinds=("occurrence",)), rule.get("objective")
        )
        self.journal.append("summary_run", {"rule": rule_id}, key=rule_id)
        n = self.journal.count("summary_run", rule_id)
        occ = f"occ:{rule_id.removeprefix('rule:')}-summary-{n:04d}"
        route = rule["effect"].get("tell", {}).get("route", grant["route"])
        subject = facts[0]["subject"] if facts else None
        return self._note(occ, "summary", "schedule", route, rule, subject, facts, counts)

    def close_collapses(self, grants: Sequence[Grant]) -> list[Note]:
        """End each route's collapse window that has run out with one summary of what it held."""
        made: list[Note] = []
        routes = {r: None for g in grants for r in (g["route"], *g["attention"]["routes"])}
        for route in routes:  # a rule may tell on any of its grant's routes
            opened = self.journal.last("collapse", route)
            closed = self.journal.last("collapse_closed", route)
            if opened is None or (closed is not None and closed.rev > opened.rev):
                continue
            if self.clock() < opened.body["until_ms"]:
                continue
            held = self.journal.entries(opened.rev - 1, kinds=("occurrence",))
            counts = self._counts([e for e in held if e.body["route"] == route], None)
            self.journal.append("collapse_closed", {"route": route}, key=route)
            occ = f"occ:collapse-{route.removeprefix('route:')}-{opened.rev}"
            made.append(self._note(occ, "summary", "sensor", route, None, None, [], counts))
        return made

    def approval_needed(self, subject: str, console: str, route: str) -> Note:
        """Tell the person that something waits at the console. The note approves nothing."""
        occ = f"occ:approval-{subject.replace(':', '-')}-{self.journal.count('note') + 1:04d}"
        return self._note(occ, "approval_needed", "system", route, None, None, [], None, console)

    def notes(self, after: int, upto: int | None = None) -> list[Note]:
        """Notes committed after a revision, each with the cursor that recovers it (SP-10)."""
        return [as_note(entry) for entry in self.journal.entries(after, upto, kinds=("note",))]

    def route(self, route: str) -> dict[str, Any] | None:
        """Find a route in the owner's registry."""
        return next((r for r in self.routes() if r["id"] == route), None) if self.routes else None

    def _account(self, route: str) -> str:
        registered = self.route(route)
        return f"quota:{registered['quota_account']}" if registered else route

    def wakes_today(self, route: str) -> int:
        """How many wakes the route's allowance has spent in the last day."""
        return self.journal.count(ALLOWANCE, self._account(route), self.clock() - DAY_MS)

    def reserve(self, grant: Grant, route: str, pool: str, occurrence: str) -> bool:
        """Reserve for an owner-fixed local watch in the same ledger as notification rules."""
        registered = self.route(route)
        if (
            registered is None
            or registered["delivery"] != "poll"
            or not registered["purchase_isolated"]
            or not grant["purchase_isolated"]
            or route not in grant["attention"]["routes"]
        ):
            return False
        with self.journal.transaction():
            if not self._room(grant, route, pool):
                return False
            self.journal.append(
                pool, {"route": route, "occurrence": occurrence}, self._account(route)
            )
        return True

    def _room(self, grant: Grant, route: str, pool: str) -> bool:
        attention = grant["attention"]
        now = self.clock()
        if pool == RESERVE:
            return (
                self.journal.count(RESERVE, self._account(route), now - DAY_MS)
                < attention["reserved_per_day"]
            )
        hour = self.journal.count(ALLOWANCE, self._account(route), now - HOUR_MS)
        return (
            hour < attention["wakes_per_hour"]
            and self.wakes_today(route) < attention["wakes_per_day"]
        )

    def _open_collapse(self, grant: Grant, route: str) -> None:
        opened = self.journal.last("collapse", route)
        closed = self.journal.last("collapse_closed", route)
        if opened is None or (closed is not None and closed.rev > opened.rev):
            until = self.clock() + grant["attention"]["summary_window_s"] * 1000
            self.journal.append("collapse", {"route": route, "until_ms": until}, key=route)

    def _counts(self, entries: Sequence[Entry], objective: str | None) -> Counts:
        tally = {"fired": 0, "suppressed": 0, "collapsed": 0}
        for entry in entries:
            if objective is None or entry.body.get("objective") == objective:
                tally[entry.body["state"]] += 1
        return Counts(
            fired=tally["fired"], suppressed=tally["suppressed"], collapsed=tally["collapsed"]
        )

    def _note(
        self,
        occ: str,
        kind: NoteKind,
        origin: Origin,
        route: str,
        rule: Rule | None,
        subject: str | None,
        facts: list[NoteFact],
        counts: Counts | None,
        console: str | None = None,
    ) -> Note:
        body: dict[str, Any] = {"id": occ, "kind": kind, "origin": origin, "at": iso(self.clock())}
        if rule is not None:
            if "objective" in rule:
                body["objective"] = rule["objective"]
            body["rule"] = rule["id"]
        if subject is not None:
            body["subject"] = subject
        if facts:
            body["facts"] = facts
        if counts is not None:
            body["counts"] = counts
        if console is not None:
            body["console"] = console
        return as_note(self.journal.append("note", {"note": body, "route": route}, key=occ))


def as_note(entry: Entry) -> Note:
    """The note an entry of kind `note` committed, with its revision and cursor."""
    note = cast(Note, dict(entry.body["note"]))
    note["journal_rev"] = entry.rev
    note["cursor"] = f"j{entry.rev}"
    return note
