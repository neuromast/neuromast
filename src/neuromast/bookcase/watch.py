"""Fixed local watches over measured shelf facts and serial observation gaps."""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

from neuromast.gateway.attention import ALLOWANCE, RESERVE
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import Fact
from neuromast.gateway.times import iso, parse_iso

PLANT = "reference-pot"
ROOM = "shelf-room"
SOIL = f"{PLANT}/soil_raw"
ORDINARY = "route:bookcase-local"
RESERVED = "route:bookcase-faults"
QUOTA = "plant-bookcase"
PRIMARY = "agent:bookcase-local"
READER = "agent:bookcase-reader"
PROBE_RULE = "rule:reference-probe-disconnected"
DRY_RULE = "rule:reference-pot-dry"
GAP_RULE = "rule:bookcase-serial-gap"
MORNING_RULE = "rule:bookcase-morning"
MORNING_SNAPSHOT = "morning_snapshot"
SEQUENCE_GAPS = "serial_sequence_gaps"
SCORE = "scored_crossing"
LAMP = "lamp_state"
UK = ZoneInfo("Europe/London")
MORNING = time(8, 30)  # Showcase schedule target in the owner's timezone.
PROBE_MESSAGE = (
    "Reference probe disconnected. Check the connector before using its reading. "
    "The trial is being watered by hand."
)
MESSAGES = {
    PROBE_RULE: PROBE_MESSAGE,
    DRY_RULE: "The reference pot has stayed dry. Check it before hand watering.",
    GAP_RULE: "Serial observation gap. Check the connection and current measurement status.",
}
DRY_HOLD_MS = 30 * 60 * 1000  # Showcase target. Require continuous fresh measurements.
DRY_PIN = "bookcase_dry_pin"


class Watch:
    """Persist a physical occurrence once. An exhausted allowance still leaves a local note."""

    def __init__(
        self, core: Gateway, soil_source: str, dry_above: int | None, dry_cal: str | None
    ) -> None:
        self.core = core
        self.soil_source = soil_source
        self.dry_above = dry_above
        self.dry_cal = dry_cal
        self.dry_since: int | None = None
        self.last_valid_until: int | None = None

    def tick(self) -> None:
        fact = self.core.state.latest(SOIL)
        if fact is None or fact["kind"] != "measured" or fact["producer"] != self.soil_source:
            return
        if fact["state"] == "fresh":
            self._clear(PROBE_RULE)
        elif fact["state"] == "unknown" and fact.get("why") == "open_circuit":
            self._episode(PROBE_RULE, fact, RESERVED, RESERVE)
        self._dry(fact)

    def _dry(self, fact: Fact) -> None:
        if (
            self.dry_above is None
            or self.dry_cal is None
            or self.core.state.calibration(self.soil_source) != self.dry_cal
        ):
            self.dry_since = self.last_valid_until = None
            self._clear(DRY_RULE)
            return
        value = fact["value"]
        if fact["state"] != "fresh" or type(value) is not int or "valid_until" not in fact:
            self.dry_since = self.last_valid_until = None
            return
        if value <= self.dry_above:
            self.dry_since = self.last_valid_until = None
            self._clear(DRY_RULE)
            return
        observed = parse_iso(fact["observed"])
        if self.dry_since is None or (
            self.last_valid_until is not None and observed > self.last_valid_until
        ):
            self.dry_since = observed
        self.last_valid_until = parse_iso(fact["valid_until"])
        if observed - self.dry_since >= DRY_HOLD_MS:
            self._episode(DRY_RULE, fact, ORDINARY, ALLOWANCE, cal=self.dry_cal)

    def gap(self, subject: str, reason: str, *, wake: bool) -> None:
        """Record loss as a summary or a reserved wake. Restart uncertainty is local only."""
        pool = RESERVE if wake else None
        self._note(GAP_RULE, subject, RESERVED, pool, reason=reason)

    def morning(self) -> None:
        """Sample the journal projection once per local date for the whole bookcase."""
        journal = self.core.journal
        now = datetime.fromtimestamp(self.core.clock() / 1000, UK)
        if now.time() < MORNING:
            return
        day = now.date().isoformat()
        with journal.transaction():
            if journal.last("bookcase_morning", day) is not None:
                return
            facts = self._morning_facts(now.date()) + self._morning_gaps(now.date())
            ident = f"occ:bookcase-morning-{day}"
            note = {
                "id": ident,
                "rule": MORNING_RULE,
                "kind": "summary",
                "origin": "schedule",
                "at": iso(self.core.clock()),
                "facts": facts,
            }
            journal.append("note", {"route": ORDINARY, "note": note}, key=ident)
            journal.append("bookcase_morning", {"occurrence": ident}, key=day)

    def _morning_facts(self, day: date) -> list[dict[str, object]]:
        """Freeze one dated packet per visible subject inside the note's schema."""
        snapshot = self.core.state.snapshot()
        yesterday = day - timedelta(days=1)
        facts: list[dict[str, object]] = []
        for subject in (PLANT, ROOM):
            rows = [
                fact for fact in snapshot if fact["subject"] == subject and fact["fact"] != SCORE
            ]
            for entry in reversed(
                self.core.journal.entries(kinds=("fact",), key=f"{subject}/{SCORE}")
            ):
                observed = datetime.fromtimestamp(parse_iso(entry.body["observed"]) / 1000, UK)
                if observed.date() == yesterday:
                    rows.append(cast(Fact, entry.body))
                    break
            fields = ("subject", "fact", "value", "state", "observed", "unit", "why", "simulated")
            facts.append(
                {
                    "subject": subject,
                    "fact": MORNING_SNAPSHOT,
                    "state": "fresh",
                    "value": [
                        {key: fact.get(key) for key in fields if key in fact}
                        for fact in rows
                        if not fact.get("world_text")
                    ],
                }
            )
        return facts

    def _morning_gaps(self, day: date) -> list[dict[str, object]]:
        """Freeze detected sequence gaps by installed subject for the morning reader."""
        since_ms = int(datetime.combine(day - timedelta(days=1), MORNING, UK).timestamp() * 1000)
        by_subject: dict[str, list[Mapping[str, object]]] = {}
        for entry in self.core.journal.entries(kinds=("gap",)):
            link = self.core.drivers.links.get(entry.body["thing"])
            if link is None or entry.at < since_ms:
                continue
            subject = str(link.description["nm:site"]["installation"])
            by_subject.setdefault(subject, []).append(
                entry.body
                | {
                    "subject": subject,
                    "reason": "sequence_gap",
                    "at": iso(entry.at),
                    "journal_rev": entry.rev,
                    "simulated": link.simulated,
                }
            )
        return [
            {"subject": subject, "fact": SEQUENCE_GAPS, "value": rows, "state": "unknown"}
            for subject, rows in sorted(by_subject.items())
        ]

    def _clear(self, rule: str) -> None:
        journal = self.core.journal
        last = journal.last("bookcase_episode", rule)
        if last is not None and last.body["active"]:
            journal.append("bookcase_episode", {"active": False}, key=rule)

    def _episode(
        self, rule: str, fact: Fact, route: str, pool: str, *, cal: str | None = None
    ) -> None:
        journal = self.core.journal
        last = journal.last("bookcase_episode", rule)
        if last is not None and last.body["active"] and last.body.get("cal") == cal:
            return
        glimpse = {key: fact[key] for key in ("subject", "fact", "value", "state")}
        with journal.transaction():
            ident = self._note(rule, fact["subject"], route, pool, facts=[glimpse])
            journal.append(
                "bookcase_episode", {"active": True, "occurrence": ident, "cal": cal}, key=rule
            )

    def _note(
        self,
        rule: str,
        subject: str,
        route: str,
        pool: str | None,
        *,
        facts: list[Mapping[str, Any]] | None = None,
        reason: str | None = None,
    ) -> str:
        journal = self.core.journal
        with journal.transaction():
            ident = f"occ:{rule.removeprefix('rule:')}-{journal.head() + 1}"
            grant = self.core.grant(PRIMARY)
            reserved = (
                pool is not None
                and grant is not None
                and self.core.attention.reserve(grant, route, pool, ident)
            )
            kind = ("blind" if pool == RESERVE else "wake") if reserved else "summary"
            note: dict[str, object] = {
                "id": ident,
                "rule": rule,
                "kind": kind,
                "origin": "system" if rule == GAP_RULE else "sensor",
                "subject": subject,
                "at": iso(self.core.clock()),
            }
            if facts:
                note["facts"] = facts
            journal.append("note", {"route": route, "note": note}, key=ident)
            journal.append(
                "occurrence",
                {
                    "id": ident,
                    "rule": rule,
                    "route": route,
                    "note": ident,
                    "state": "fired" if reserved else "collapsed" if pool else "fired",
                    "message": MESSAGES[rule],
                    "reason": reason,
                },
                key=rule,
            )
        return ident
