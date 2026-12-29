"""An in-memory gateway that honours the seam's contract, built on the scripted records."""

import json
from collections.abc import Mapping
from typing import Any

from neuromast.data import VECTORS
from neuromast.mcp.seam import Delivery, GatewayError, JsonObject, NoteKind, NotePage, Scope

RECORDS = VECTORS / "fixtures" / "records"
THING = "urn:nm:thing:31b611ee33e02a2d"
LAMP = THING + "/lamp"
LAMP_BOUND_MS = 500
HOOK = "https://hooks.example/neuromast"

ACT: frozenset[Scope] = frozenset({"observe", "watch", "act", "stop", "setup"})
OBSERVE: frozenset[Scope] = frozenset({"observe"})
STOP_ONLY: frozenset[Scope] = frozenset({"stop"})


def _for_ms(args: JsonObject) -> int:
    values = args.get("args")
    value = values.get("for_ms", 0) if isinstance(values, Mapping) else 0
    return value if isinstance(value, int) else 0


def record(name: str) -> dict[str, Any]:
    """One scripted record from design/v0.5/vectors/fixtures/records."""
    return json.loads((RECORDS / f"{name}.json").read_text())


class FakeGateway:
    """A basil probe and an attention lamp whose device refuses pulses over 500 ms."""

    def __init__(self) -> None:
        self.grants: dict[str, frozenset[Scope]] = {
            "agent:act": ACT,
            "agent:reader": OBSERVE,
            "agent:stopper": STOP_ONLY,
            "agent:none": frozenset(),
        }
        self.tokens = {"token-act": "agent:act"}
        self.rev = 262
        self.retained_from = 200
        self.boot, self.thing_rev = "b7", 1
        self.outcomes: dict[str, dict[str, Any]] = {}
        self.effects: list[tuple[str, int]] = []
        self.latched: set[str] = set()
        self.lose_reply: set[str] = set()
        self.journal: list[dict[str, Any]] = []
        self.retrievals: list[tuple[str, str]] = []
        self.deliveries: list[tuple[str, str, str, str | None, Delivery, int]] = []
        self.calls: list[str] = []
        self.answer: dict[str, Any] | None = None
        self.withheld: set[str] = set()
        """Notes the gateway holds back from a push, as SP-30 would."""

    def widen(self, principal: str, *scopes: Scope) -> None:
        """Add scopes to a principal's grant."""
        self.grants[principal] = self.grants[principal] | frozenset(scopes)

    def _bump(self) -> int:
        self.rev += 1
        return self.rev

    def add_note(self, kind: NoteKind = "wake", objective: str = "obj:basil") -> dict[str, Any]:
        """Journal one note, as a rule firing would."""
        note = record("note")
        rev = self._bump()
        note.update(
            id=f"occ:basil-{rev:04d}",
            kind=kind,
            objective=objective,
            journal_rev=rev,
            cursor=f"j{rev}",
        )
        self.journal.append(note)
        return note

    async def authenticate(self, token: str) -> str | None:
        return self.tokens.get(token)

    async def scopes(self, principal: str) -> frozenset[Scope]:
        return self.grants.get(principal, frozenset())

    async def describe(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("describe")
        what = args.get("what")
        if what is None:
            card = record("describe-card")
            card.update(journal_rev=self.rev, scopes=sorted(self.grants[principal]))
            card["things"][0].update(boot=self.boot, rev=self.thing_rev)
            return card
        if what == "grant":
            return {"site": "bench", "journal_rev": self.rev, "grant": record("grant")}
        if what in ("thing", "objective", "recipe"):
            return {**record(f"describe-{what}"), "journal_rev": self.rev}
        return {"site": "bench", "journal_rev": self.rev, "simulated": True}

    async def observe(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("observe")
        rev, mode = self.rev, args["mode"]
        if mode == "snapshot":
            return {**record("observe-snapshot"), "journal_rev": rev, "cursor": f"j{rev}"}
        if mode == "command":
            outcome = self.outcomes.get(str(args["cmd"]))
            if outcome is None:
                raise GatewayError(f"no request with cmd {args['cmd']}")
            return {"mode": "command", "journal_rev": rev, "command": outcome}
        if mode == "history":
            return {"mode": "history", "journal_rev": rev, "points": []}
        after = int(str(args.get("cursor", "j0"))[1:])
        notes = [n for n in self.journal if n["journal_rev"] > after]
        entries = [
            {"kind": "note", "id": n["id"], "journal_rev": n["journal_rev"], "at": n["at"]}
            for n in notes
        ]
        if mode == "log":
            return {"mode": "log", "journal_rev": rev, "cursor": f"j{rev}", "entries": entries}
        changes = {"facts": [], "notes": notes, "entries": entries}
        return {"mode": "changes", "journal_rev": rev, "cursor": f"j{rev}", **changes}

    async def evidence(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("evidence")
        found = record("evidence-result")
        if args["handle"] == found["handle"]:
            return found
        refusal = {"reason": "expired", "field": "handle", "enforcer": "gateway", "retry": "never"}
        return {"handle": args["handle"], "journal_rev": self.rev, "refused": refusal}

    async def objective(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("objective")
        if args["action"] == "propose":
            return {**record("objective-propose-result"), "journal_rev": self._bump()}
        test = record("objective-test-result")
        if args["action"] == "test":
            return {**test, "journal_rev": self._bump()}
        state = {"arm": "armed", "pause": "paused", "retire": "retired"}.get(str(args["action"]))
        status = {"id": args["id"], "digest": test["digest"], "state": state or "tested"}
        return {"action": args["action"], "journal_rev": self.rev, **status}

    def deadline(self, args: JsonObject) -> int | None:
        return None

    async def request(
        self, principal: str, args: JsonObject, deadline_ms: int | None = None
    ) -> JsonObject:
        self.calls.append("request")
        if self.answer is not None:
            return self.answer
        cmd = str(args["cmd"])
        if cmd in self.outcomes:
            return {**self.outcomes[cmd], "journal_rev": self._bump(), "dup": True}
        base: dict[str, Any] = {
            "cmd": cmd,
            "receipt": f"rcpt:{self._bump():04d}",
            "journal_rev": self.rev,
        }
        action = args["action"]
        if action == "stop":
            self.latched.add(str(args["scope"]))
            result = {**base, "state": "safe", "basis": "reported", "latched": True}
        elif (refusal := self._check(args)) is not None:
            result = {
                **base,
                "refused": {**refusal, "dry": True} if action == "dry_run" else refusal,
            }
        elif action == "dry_run":
            return {**base, "dry": True}
        else:
            self.effects.append((str(args["target"]), _for_ms(args)))
            if cmd in self.lose_reply:
                result = {**base, "state": "unknown", "fenced": True}
            else:
                result = {**base, "state": "completed", "basis": "reported"}
        if action != "dry_run":
            self.outcomes[cmd] = result
        return result

    def _check(self, args: JsonObject) -> dict[str, Any] | None:
        target = str(args["target"])
        if target in self.latched or THING + "/all" in self.latched:
            return {"reason": "stop_latched", "enforcer": "device", "retry": "after_local_reset"}
        if args["action"] == "request" and args.get("expect_rev") != self.thing_rev:
            stale = {
                "field": "expect_rev",
                "value": args.get("expect_rev"),
                "bound": self.thing_rev,
            }
            return {
                "reason": "stale_revision",
                **stale,
                "enforcer": "gateway",
                "retry": "new_admission",
            }
        for_ms = _for_ms(args)
        if for_ms > LAMP_BOUND_MS:
            bound = {"field": "for_ms", "value": for_ms, "unit": "ms", "bound": LAMP_BOUND_MS}
            return {"reason": "out_of_range", **bound, "enforcer": "device", "retry": "never"}
        return None

    async def routine(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("routine")
        return {**record("routine-propose-result"), "journal_rev": self._bump()}

    async def setup(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("setup")
        return {**record("setup-probe-replaced-result"), "journal_rev": self._bump()}

    async def artifact(self, principal: str, args: JsonObject) -> JsonObject:
        self.calls.append("artifact")
        refusal = {
            "reason": "prereq",
            "field": "approval",
            "enforcer": "authority",
            "retry": "after_owner",
        }
        return {"action": args["action"], "journal_rev": self._bump(), "refused": refusal}

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        if "observe" not in self.grants.get(principal, frozenset()):
            raise GatewayError("this principal has no live grant with observe")
        if cursor is None:
            return NotePage([], f"j{self.rev}")
        after = int(cursor[1:])
        wanted = [
            n
            for n in self.journal
            if n["journal_rev"] > after
            and n["kind"] in kinds
            and objective in (None, n.get("objective"))
        ]
        page = wanted[:limit]
        self.retrievals.extend((principal, n["id"]) for n in page)
        end = page[-1]["cursor"] if len(wanted) > limit else f"j{self.rev}"
        return NotePage(page, end, truncated=after < self.retained_from, more=len(wanted) > limit)

    async def deliverable(
        self, principal: str, note: str, webhook_route: str | None = None
    ) -> bool:
        return "observe" in self.grants.get(principal, frozenset()) and note not in self.withheld

    async def webhook_route(self, principal: str, url: str) -> str | None:
        return "route:dots" if url == HOOK else None

    async def record_delivery(
        self,
        principal: str,
        note: str,
        delivery: str,
        route: str | None,
        outcome: Delivery,
        attempt: int,
    ) -> None:
        self.deliveries.append((principal, note, delivery, route, outcome, attempt))
