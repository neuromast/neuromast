"""The gateway core: the API the MCP server calls with each principal it has authenticated."""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any, cast

from ..contract.canonical import digest
from ..contract.messages import Result
from ..data import read_json
from .admission import AuthorityClient
from .artifacts import Artifacts
from .attention import Attention, as_note
from .driver_host import DriverHost, Link, SerialSession
from .evidence import EvidenceStore
from .executor import Executor, as_receipt, monotonic_ms
from .holds import hold_cost
from .inventory import add_recipe, attention_lines, inventory
from .journal import UNVERIFIED, Entry, Journal
from .records import (
    Fact,
    Grant,
    Input,
    Note,
    NoteFact,
    Objective,
    Rule,
    Scope,
    Then,
    errors,
    record_digest,
    refusal,
)
from .routines import Run, check_fact, inputs_for, step_args, step_cmd, within_approval
from .rules import (
    Timing,
    arm_mode,
    check,
    current_values,
    holds,
    input_units,
    replay,
    requires_replay,
    unit_conflict,
)
from .setup import Commissioning
from .state import BUILDERS, WorldState
from .times import Clock, iso, parse_iso, since

REPLAY_SINCE = "P7D"
LOG_KINDS = ("receipt", "note", "delivery", "retrieval", "run")


class ScopeError(PermissionError):
    """The principal holds no grant with the scope a read needs; the tool should not be listed."""


class Gateway:
    """Journal, world state, objectives and rules, notes, the executor and the driver host."""

    def __init__(
        self,
        journal: Journal,
        drivers: DriverHost,
        authority: AuthorityClient,
        clock: Clock,
        site: str = "bench",
        monotonic: Clock = monotonic_ms,
    ) -> None:
        self.journal = journal
        self.drivers = drivers
        self.authority = authority
        self.clock = clock
        self.site = site
        # No fact, objective or command from disk may enter a projection before this check.
        journal.check(force=True)
        self.state = WorldState(journal, clock)
        self.drivers.on_loss = self._link_unavailable
        for link in self.drivers.links.values():
            if link.lost:
                link.loss_pending = not self._link_unavailable(link)
        self.commissioning = Commissioning(journal, drivers, self.state)
        self.artifacts = Artifacts(journal, drivers, authority)
        self.attention = Attention(journal, clock, authority.routes)
        self.evidence_store = EvidenceStore(drivers, clock, self.state.observations)
        self.executor = Executor(journal, drivers, authority, clock, monotonic, self.state.latest)
        self._timing: dict[str, Timing] = {}
        # The latest objective and rule record by id, as a scan of the journal gives them, and
        # the journal (floor, head, head's signature) they were read up to (SEC-2).
        self._objective_index: dict[str, Objective] = {}
        self._rule_index: dict[str, Rule] = {}
        self._indexed: tuple[int, int, str | None] | None = None
        self._usable: dict[str, int] = {}
        self._read_at: dict[str, int] = {}
        self._recovered = False
        self._runs: dict[str, Run] = {}
        if not journal.quarantined:
            self.executor.prepare_recovery()
        self._closed_runs: set[str] = set()
        self._stop_grants: dict[str, Grant] = {}
        # The last grant revision each principal held, to name a scope change on the card.
        self._grants_seen: dict[str, Grant] = {}
        self._grant_changes: dict[str, str] = {}
        self._refresh_grants()

    # Who may do what.

    def _refresh_grants(self) -> dict[str, Grant]:
        grants = {grant["principal"]: grant for grant in self.authority.grants()}
        # A stop-only snapshot is safe to use while signing is down. Executor still
        # checks scope and expiry, and successful refreshes replace revoked grants.
        self._stop_grants = {
            principal: grant for principal, grant in grants.items() if "revoked" not in grant
        }
        for principal, grant in self._stop_grants.items():
            seen = self._grants_seen.get(principal)
            if seen is not None and seen["revision"] != grant["revision"]:
                self._grant_changes[principal] = grant_change(seen, grant)
            self._grants_seen[principal] = grant
        return grants

    def grant(self, principal: str) -> Grant | None:
        """The principal's grant as the authority service holds it, if live."""
        grant = self._refresh_grants().get(principal)
        if grant and "revoked" not in grant and parse_iso(grant["expires"]) > self.clock():
            return grant
        return None

    def scopes(self, principal: str) -> list[Scope]:
        """The scopes that decide which tools a principal is listed (SP-7)."""
        grant = self.grant(principal)
        return list(grant["scopes"]) if grant else []

    # The agent's reads: they change no gateway state (SP-9).

    def describe(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        """`nm_describe`: the first-connection card, and one record when asked for."""
        grant = self._grant(principal, "observe", diagnostic=True)
        links = list(self.drivers.links.values())
        if not self.journal.check():
            return {
                "site": self.site,
                "journal_rev": 0,
                "simulated": any(link.simulated for link in links),
                "things": [_thing_line(link) for link in links],
                "scopes": grant["scopes"],
                "next": f"{UNVERIFIED} Only authorized stops remain available.",
            }
        rev = self.journal.head()
        card: dict[str, Any] = {
            "site": self.site,
            "journal_rev": rev,
            "simulated": any(link.simulated for link in links),
            "things": [_thing_line(link) for link in links],
            "cameras": inventory(links, self.state.latest),
            "subjects": [{"id": s, "state": self._subject_line(s)} for s in grant["subjects"]],
            "scopes": grant["scopes"],
            "left": self._left(grant),
            "objectives": [
                {"id": o["id"], "revision": o["revision"], "state": o["state"], "words": o["words"]}
                for o in self._objectives().values()
                if set(o["subjects"]) & set(grant["subjects"])
            ],
            "approvals_pending": self._pending(principal),
        }
        changed = [*filter(None, [self._grant_changes.get(principal)])]
        changed += attention_lines(card["cameras"])
        if self.journal.retained_only:
            changed.append(
                "Earlier commands cannot be verified after retention. New actions are blocked. "
                "For current readings use nm_observe in snapshot mode. Keep the gap unknown. "
                "Ask the owner to restore verified history. Authorized stops remain available."
            )
        for effect in () if self.journal.retained_only else grant["effects"]:
            key, target = effect["budget_key"], effect["target"]
            if key in self.executor.recovering:
                changed.append(f"Recovering {target}. Check the last command and device health.")
            elif key in self.executor.awaiting_supervision:
                changed.append(f"A new start on {target} needs local supervision after recovery.")
        card["next"] = " ".join(changed) if changed else "none"
        what, ident = params.get("what"), params.get("id")
        if what == "thing" and ident in self.drivers.links:
            link = self.drivers.links[cast(str, ident)]
            card["thing"] = link.description
            card["cal"] = self.commissioning.calibrations(str(ident), link, grant)
            card["thing_state"] = {
                "health": link.health,
                "boot": link.session.boot,
                "rev": link.rev,
                "latched": link.latched,
                "inhibited": link.inhibited,
            }
        elif (
            what == "objective"
            and (objective := self._objectives().get(cast(str, ident))) is not None
            and (  # as the card lists them: the author's, or one on the grant's subjects
                objective["author"] == principal
                or set(objective["subjects"]) & set(grant["subjects"])
            )
        ):
            card["objective"] = objective
            card["rules"] = [r for r in self._rules().values() if r.get("objective") == ident]
        elif what in ("recipes", "recipe"):
            add_recipe(card, listing=what == "recipes", identity=ident)
        elif what == "routes":
            card["routes"] = [
                r for r in self.authority.routes() if r["id"] in grant["attention"]["routes"]
            ]
        elif what == "grant":
            card["grant"] = grant
        elif what == "approvals":
            mine = [a for a in self.authority.approvals() if a.get("principal") == principal]
            card["approvals"] = mine
        return card

    def observe(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        """`nm_observe`: a snapshot and its cursor from one revision, changes, history, the log."""
        grant = self._grant(principal, "observe")
        if errors(params, "tools/nm_observe.json"):
            raise ValueError(errors(params, "tools/nm_observe.json"))
        rev = self.journal.head()
        mode = params["mode"]
        subject = params.get("subject")
        if mode in ("snapshot", "changes"):
            self._check_loss_projection()
        if mode == "snapshot":
            facts = self.state.snapshot(subject=subject)
            return {
                "mode": mode,
                "journal_rev": rev,
                "cursor": f"j{rev}",
                "facts": self._fact_views(grant, facts),
            }
        if mode == "history":
            if subject not in grant["subjects"]:
                return {"mode": mode, "journal_rev": rev, "points": []}
            now = self.clock()
            until = since(params["until"], now) if "until" in params else now
            key = f"{subject}/{params['fact']}"
            points = self.state.history(
                key, since(params["since"], now), until, params.get("limit", 1000)
            )
            return {"mode": mode, "journal_rev": rev, "points": points}
        if mode == "command":
            view = self._command_view(params["cmd"])
            if view is None and self.journal.retained_only:
                # Its original receipt may have been in the missing prefix.
                return {
                    "mode": mode,
                    "journal_rev": rev,
                    "gap": True,
                    "command": {
                        "cmd": params["cmd"],
                        "state": "unknown",
                        "receipt": "rcpt:none",
                        "journal_rev": rev,
                    },
                }
            if view is None:
                data = refusal("unsupported", "never", field="cmd")
                view = {
                    "cmd": params["cmd"],
                    "refused": data,
                    "receipt": "rcpt:none",
                    "journal_rev": rev,
                }
            return {"mode": mode, "journal_rev": rev, "command": view}
        after = self._after(params)
        result: dict[str, Any] = {"mode": mode, "journal_rev": rev, "cursor": f"j{rev}"}
        if after is None:
            snapshot = self.state.snapshot(subject=subject)
            return result | {
                "gap": True,
                "facts": self._fact_views(grant, snapshot),
                "notes": [],
                "entries": [],
            }
        kinds = tuple(params.get("kinds", LOG_KINDS))
        if "receipt" in kinds:  # a dry run's receipt is listed with the others, marked `dry`
            kinds += ("dry_run",)
        entries = [
            _log_line(e)
            for e in self.journal.entries(after, rev, kinds=kinds)
            if self._sees(principal, grant, e)
        ]
        if mode == "log":
            return result | {"entries": entries}
        changes = self.state.changes(after, rev, subject)
        notes = self.journal.entries(after, rev, kinds=("note",))
        return result | {
            "facts": self._fact_views(grant, changes),
            "notes": [as_note(e) for e in notes if self._sees(principal, grant, e)],
            "entries": entries,
        }

    def _command_view(self, cmd: str) -> dict[str, Any] | None:
        view = self.executor.command(cmd)
        if (
            view is not None
            and view.get("state") == "accepted"
            and cmd not in self._runs
            and self.journal.last("routine_run", cmd) is not None
        ):
            # A restarted scheduler has no live run. Recovery will journal the outcome.
            return {k: view[k] for k in ("cmd", "receipt", "journal_rev")} | {"state": "unknown"}
        return view

    def _sees(self, principal: str, grant: Grant, entry: Entry) -> bool:
        """Whether a journal entry is the caller's to read, checked before it is serialised.

        A note needs one of the grant's routes, and every subject it names among the grant's
        subjects; a delivery or run follows its note; a retrieval is the caller's own; a receipt
        or dry run is the caller's own, or on a thing that serves one of the grant's subjects.
        """
        if entry.kind == "note":
            if "status" in entry.body and not self.attention.status_visible(grant, entry):
                return False
            note = entry.body["note"]
            named = {note.get("subject"), *(f["subject"] for f in note.get("facts", ()))}
            return entry.body["route"] in grant["attention"]["routes"] and (
                named - {None} <= set(grant["subjects"])
            )
        if entry.kind in ("delivery", "run"):
            note = self.journal.last("note", str(entry.key))
            return note is not None and self._sees(principal, grant, note)
        if entry.body.get("principal") == principal:
            return True
        if entry.kind not in ("receipt", "dry_run"):
            return False
        link = self.drivers.links.get(str(entry.body["target"]).rpartition("/")[0])
        return link is not None and bool(_subjects(link) & set(grant["subjects"]))

    def _fact_views(self, grant: Grant, facts: Sequence[Fact]) -> list[Fact]:
        return [
            self.evidence_store.view(grant, fact)
            for fact in facts
            if fact["subject"] in grant["subjects"]
        ]

    def evidence(self, principal: str, params: Mapping[str, object]) -> Mapping[str, object]:
        """Release verified masked bytes only to the principal the handle names."""
        if not self.journal.check():
            raise OSError(UNVERIFIED)
        handle = str(params.get("handle", ""))
        store = self.evidence_store
        key = store.handles.get(handle)
        capture = store.samples.get(key[1]) if key and key[0] == principal else None
        if capture is None or not store.allowed(self.grant(principal), capture):
            reason = (
                "expired"
                if capture is not None and capture.expires_ms <= self.clock()
                else "denied"
            )
            return store.refused(handle, self.journal.head(), reason)
        result = store.fetch(principal, handle)
        current = self.grant(principal)
        if result is None or current is None or not store.allowed(current, capture):
            return store.refused(handle, self.journal.head(), "unavailable")
        entry = self.journal.append("retrieval", {"principal": principal, "handle": handle})
        camera = current["attention"].get("camera")
        assert camera is not None
        return store.result(handle, entry.rev, result, camera["retention_s"])

    def artifact(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        """Stage, evaluate, install or read an artifact under the live build grant."""
        return self.artifacts.call(self._grant(principal, "build", call=False), params)

    # Watching: objectives and notification rules.

    def objective(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        """`nm_objective`: propose, test, arm, pause, resume, retire and status."""
        grant = self._grant(principal, "watch")
        action = str(params.get("action"))
        found = errors(params, "tools/nm_objective.json")
        if found:
            return self._refused(action, params, refusal("denied", "never", field="params"))
        if action == "propose":
            return self._propose(principal, grant, params)
        ident = str(params["id"])
        record: Mapping[str, Any] | None = self._objectives().get(ident) or self._rules().get(ident)
        if record is None or record["author"] != principal:
            return self._refused(action, params, refusal("denied", "never", field="id"))
        if action == "test":
            return self._test(grant, cast(Rule, record), params)
        if action == "arm" and ident.startswith("obj:") and _past(record["expires"], self.clock()):
            return self._refused(action, params, refusal("expired", "never", field="expires"))
        if action == "arm":
            return self._arm(principal, grant, record, str(params["digest"]))
        if action == "status":
            return self._status(action, record)
        if (action == "resume" and record["state"] != "paused") or (
            action == "pause" and record["state"] in ("expired", "retired", "suspended")
        ):
            return self._refused(action, params, refusal("prereq", "never", field="state"))
        state = {"pause": "paused", "retire": "retired"}.get(action)
        if state is None and ident.startswith("obj:"):
            state = "active"
        elif state is None:  # resume: a rule that was armed passes every arming check again
            if "approval" in record and "then" not in record["effect"]:
                return self._arm(principal, grant, record, str(record["digest"]), action)
            state = "tested"  # an acting rule rearms only on its live console approval (SP-20)
        return self._status(action, self._save(dict(record) | {"state": state}))

    def routine(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        """`nm_routine` for rules that act: propose, test, retune, status, list; never approve."""
        grant = self._grant(principal, "act")
        action = str(params.get("action"))
        if errors(params, "tools/nm_routine.json"):
            return self._refused(action, params, refusal("denied", "never", field="params"))
        routines = {
            str(e.key): e.body
            for e in self.journal.entries(kinds=("routine",))
            if e.body["author"] == principal
        }
        if action == "propose" and "routine" in params:
            return self._propose_routine(principal, grant, params["routine"])
        if (routine := routines.get(str(params.get("id")))) is not None:
            return self._routine_record(action, grant, params, routine)
        mine = {
            k: r
            for k, r in self._rules().items()
            if r["author"] == principal and "then" in r["effect"]
        }
        if action == "list":
            return {
                "action": action,
                "journal_rev": self.journal.head(),
                "rules": list(mine.values()),
                "routines": [self._routine_view(r) for r in routines.values()],
            }
        if action == "propose":
            return self._propose_acting(principal, grant, params["rule"])
        rule = mine.get(str(params["id"]))
        if rule is None:
            return self._refused(action, params, refusal("denied", "never", field="id"))
        if action == "test":
            return self._test(grant, rule, params)
        if action == "retune":
            return self._retune(rule, params)
        return self._status(action, rule)

    def _propose_routine(
        self,
        principal: str,
        grant: Grant,
        proposal: dict[str, Any],
    ) -> Mapping[str, object]:
        ident = str(proposal["id"])
        prior = self.journal.last("routine", ident)
        if proposal["author"] != principal or (
            prior is not None and prior.body["author"] != principal
        ):
            return self._refused("propose", {}, refusal("denied", "never", field="author"))
        targets = self._routine_targets(proposal)
        if not targets or not targets <= {e["target"] for e in grant["effects"]}:
            return self._refused("propose", {}, refusal("denied", "after_owner", field="target"))
        if parse_iso(proposal["expires"]) <= self.clock():
            return self._refused("propose", {}, refusal("expired", "never", field="expires"))
        report = self._routine_plan(proposal, grant, None, dry=False)
        if report:
            return self._refused(
                "propose", {}, refusal("prereq", "never", field="steps", value=report)
            )
        if prior is not None and prior.body["digest"] == record_digest(proposal):
            return dict(self._status("propose", prior.body)) | {"where": "console"}
        routine = self._save(
            proposal
            | {
                "revision": 1 if prior is None else prior.body["revision"] + 1,
                "state": "proposed",
            }
        )
        # Queue approval only after a successful test of this exact routine.
        return dict(self._status("propose", routine)) | {"where": "console"}

    def _routine_record(
        self,
        action: str,
        grant: Grant,
        params: Mapping[str, Any],
        routine: dict[str, Any],
    ) -> Mapping[str, object]:
        ident = str(routine["id"])
        if action == "status":
            return self._status(action, self._routine_view(routine))
        if action == "retune":
            if params["digest"] != routine["digest"]:
                return self._refused(
                    action, params, refusal("stale_revision", "never", field="digest")
                )
            if not self._routine_approvals(routine):
                return self._refused(
                    action, params, refusal("denied", "after_owner", field="approval")
                )
            previous = self.journal.last("routine_tuned", ident)
            old: dict[str, Any] = (
                previous.body["values"]
                if previous and previous.body["digest"] == routine["digest"]
                else {}
            )
            names: dict[str, Any] = params["tuned"]
            if any(not name.startswith("value:") for name in names):
                return self._refused(action, params, refusal("denied", "never", field="tuned"))
            values = old | {name.removeprefix("value:"): value for name, value in names.items()}
            try:
                selected = inputs_for(routine, values)
            except ValueError:
                return self._refused(
                    action,
                    params,
                    refusal(
                        "out_of_range",
                        "never",
                        field="tuned",
                        value=values,
                        bound=routine.get("inputs", []),
                    ),
                )
            if not self._routine_approvals(routine, selected):
                return self._refused(
                    action,
                    params,
                    refusal(
                        "out_of_range",
                        "after_owner",
                        field="tuned",
                        value=values,
                        bound="approval",
                    ),
                )
            problems = self._routine_plan(routine, grant, selected, dry=False)
            if problems:
                return self._refused(
                    action, params, refusal("prereq", "never", field="steps", value=problems)
                )
            self.journal.append(
                "routine_tuned", {"digest": routine["digest"], "values": values}, key=ident
            )
            return {
                "action": action,
                "id": ident,
                "digest": routine["digest"],
                "state": "approved",
                "tuned": names,
                "journal_rev": self.journal.head(),
            }
        now = self.clock()
        start = since(params.get("replay_since", REPLAY_SINCE), now)
        problems = self._routine_plan(routine, grant, None, dry=True)
        samples = fired = 0
        for step in routine["steps"]:
            if step["do"] != "check":
                continue
            facts = [
                f for f in self._history(step["fact"]) if start <= parse_iso(f["observed"]) <= now
            ]
            samples += len(facts)
            matched = any(check_fact(step, fact, parse_iso(fact["observed"])) for fact in facts)
            fired += int(matched)
            if not matched:
                problems.append(f"No matching measured sample for {step['fact']}")
        replay_result = {
            "from": iso(start),
            "until": iso(now),
            "samples": samples,
            "fired": fired,
            "would_exceed_budget": any("budget" in p for p in problems),
            "outputs_inhibited": True,
            "passed": not problems,
            "reasons": problems,
        }
        if not problems:
            routine = self._save(routine | {"state": "tested"})
            for target in sorted(self._routine_targets(routine)):
                self.authority.ask(
                    "routine", "act", grant["principal"], target, routine, replay=replay_result
                )
            self.journal.append(
                "asked", {"principal": grant["principal"], "digest": routine["digest"]}, key=ident
            )
        return {
            "action": "test",
            "id": ident,
            "digest": routine["digest"],
            "state": routine["state"],
            "replay": replay_result,
            "journal_rev": self.journal.head(),
        }

    def _routine_targets(self, routine: Mapping[str, Any]) -> set[str]:
        return {str(step["target"]) for step in routine["steps"] if step["do"] == "write"}

    def _routine_view(self, routine: dict[str, Any]) -> dict[str, Any]:
        approved = self._routine_approvals(routine)
        if approved:
            return routine | {"state": "approved", "approval": next(iter(approved.values()))}
        return routine

    def _routine_approvals(
        self,
        routine: Mapping[str, Any],
        values: Mapping[str, bool | int] | None = None,
        *,
        pinned: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        targets = self._routine_targets(routine)
        digest, now = record_digest(routine), self.clock()
        found = {
            str(a["target"]): str(a["id"])
            for a in self.authority.approvals()
            if a["kind"] == "routine"
            and a["scope"] == "act"
            and a["subject"] == routine["id"]
            and a["principal"] == routine["author"]
            and a["subject_digest"] == digest
            and a["target"] in targets
            and (pinned is None or pinned.get(a["target"]) == a["id"])
            and parse_iso(a["expires"]) > now
            and "revoked" not in a
            and (values is None or within_approval(values, a))
        }
        return found if targets <= found.keys() else {}

    def _routine_plan(
        self,
        routine: Mapping[str, Any],
        grant: Grant,
        selected: Mapping[str, bool | int] | None,
        *,
        dry: bool,
    ) -> list[str]:
        problems: list[str] = []
        cost = duration = 0
        try:
            high = inputs_for(routine, selected or {}, worst=selected is None)
            low = inputs_for(
                routine, selected or {k: False for k, v in high.items() if type(v) is bool}
            )
            writable: set[str] = set()
            for index, step in enumerate(routine["steps"]):
                if step["do"] == "wait":
                    duration += step["ms"]
                    continue
                if step["do"] == "check":
                    if step["producer"] not in grant["attention"]["inputs"]:
                        problems.append("A measured producer is outside the grant")
                    continue
                if step["do"] == "stop":
                    if step["scope"] not in writable:
                        problems.append(
                            "A stop must name a stop domain written earlier in the routine"
                        )
                    continue
                target = step["target"]
                thing, _, ref = target.rpartition("/")
                link = self.drivers.links.get(thing)
                action: dict[str, Any] | None = (
                    link.description["actions"].get(ref) if link else None
                )
                if action is None or action["nm:type"] == "run":
                    problems.append(f"Unsupported routine write to {target}")
                    continue
                writable.add(f"{thing}/{action['nm:stop']}")
                costs: list[int] = []
                args_ok: list[dict[str, Any]] = []
                for values in (high, low):
                    args = step_args(step, values)
                    ms = hold_cost(action, args, action["nm:limits"]["max_window_ms"])
                    costs.append(ms)
                    if dry and args not in args_ok:
                        args_ok.append(args)
                        test = self.executor.request(
                            grant["principal"],
                            grant,
                            {
                                "action": "dry_run",
                                "target": target,
                                "args": args,
                                "cmd": step_cmd(f"replay-{self.journal.head()}", index),
                            },
                        )
                        if "refused" in test:
                            problems.append(
                                f"{target} dry run refused: {test['refused']['reason']}"
                            )
                cost += max(costs)
                duration += max(costs) + int(action["nm:limits"]["settle_ms"])
        except (ValueError, KeyError, TypeError):
            return ["A routine input or argument is invalid"]
        if cost > routine["max_cost"].get("on_ms", 0):
            problems.append("The routine exceeds its on-time budget")
        if duration > routine["max_run_ms"]:
            problems.append("The routine exceeds its maximum run time")
        return problems

    def _run_routine(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        *,
        rule: Rule | None = None,
        occurrence: str | None = None,
    ) -> dict[str, Any]:
        cmd = str(params["cmd"])
        if blocked := self.executor.journal_refusal(cmd):
            return blocked
        ident = f"routine:{str(params['routine']).removeprefix('artifact:')}"
        recorded = self.journal.last("routine_run", cmd)
        request = dict(params) | {"principal": principal}
        if grant is None or "act" not in grant["scopes"]:
            data = refusal("denied", "after_owner", field="grant")
        elif recorded is not None:
            prior = recorded.body
            if not self._can_repeat_routine(grant, prior):
                data = refusal("denied", "after_owner", field="target")
            elif (
                prior["routine"] != params["routine"]
                or prior["digest"] != params["digest"]
                or json.dumps(prior.get("inputs", {}), sort_keys=True)
                != json.dumps(params.get("inputs", {}), sort_keys=True)
            ):
                data = refusal("command_conflict", "never", field="cmd")
            else:
                answer = self._command_view(cmd)
                if answer is None:
                    answer = self.executor.routine_outcome(principal, grant, cmd, ident, "unknown")
                return answer | {"dup": True}
        elif self.executor.command(cmd) is not None:
            data = refusal("command_conflict", "never", field="cmd")
        elif (
            routine := self.artifacts.installed_routine(
                principal, str(params["routine"]), str(params["digest"])
            )
        ) is None:
            data = refusal("stale_revision", "after_owner", field="digest")
        elif rule is not None and self._routine_targets(routine) != {
            rule["effect"].get("then", {}).get("target")
        }:
            data = refusal("denied", "after_owner", field="target")
        elif (
            blocked := self.executor.routine_target_refusal(grant, self._routine_targets(routine))
        ) is not None:
            data = blocked
        elif self._routine_approvals(routine) and parse_iso(routine["expires"]) > self.clock():
            tuned = self.journal.last("routine_tuned", ident)
            defaults: dict[str, Any] = (
                tuned.body["values"] if tuned and tuned.body["digest"] == routine["digest"] else {}
            )
            try:
                values = inputs_for(routine, defaults | params.get("inputs", {}))
            except ValueError:
                data = refusal(
                    "out_of_range",
                    "never",
                    field="inputs",
                    value=params.get("inputs", {}),
                    bound=routine.get("inputs", []),
                )
            else:
                if not (selected := self._routine_approvals(routine, values)):
                    data = refusal(
                        "out_of_range",
                        "after_owner",
                        field="inputs",
                        value=values,
                        bound="approval",
                    )
                elif self._routine_plan(routine, grant, values, dry=False):
                    data = refusal("prereq", "after_owner", field="steps")
                else:
                    now = self.executor.monotonic()
                    started = self.authority.routine_start(
                        cmd, principal, routine, values, selected, rule
                    )
                    if "refused" in started:
                        data = started["refused"]
                    else:
                        approval = next(iter(selected.values()))
                        self.journal.append(
                            "routine_run",
                            request | {"approval": approval, "targets": sorted(selected)},
                            key=cmd,
                        )
                        accepted = self.executor.routine_outcome(
                            principal, grant, cmd, ident, "accepted", approval
                        )
                        self._runs[cmd] = Run(
                            routine,
                            values,
                            selected,
                            grant,
                            cmd,
                            now + int(routine["max_run_ms"]),
                            now,
                            rule=rule,
                            occurrence=occurrence,
                        )
                        return accepted
        else:
            data = refusal("denied", "after_owner", field="approval")
        return self.executor.routine_outcome(principal, grant, cmd, ident, "failed", refused=data)

    def _can_repeat_routine(self, grant: Grant, prior: Mapping[str, Any]) -> bool:
        targets = set(prior.get("targets", ()))
        if not targets:  # Routine runs written before targets were recorded on the parent.
            ident = f"routine:{str(prior['routine']).removeprefix('artifact:')}"
            for entry in self.journal.entries(kinds=("routine",), key=ident):
                if entry.body["digest"] == prior["digest"] == record_digest(entry.body):
                    targets = self._routine_targets(entry.body)
                    break
        return (
            bool(targets)
            and self.executor.routine_target_refusal(grant, targets, check_latch=False) is None
        )

    def _step_routines(self, grants: Mapping[str, Grant]) -> None:
        for run in list(self._runs.values()):
            if run.waiting is not None:
                outcome = self.executor.command(run.waiting)
                state = outcome.get("state") if outcome else "unknown"
                if state not in ("accepted", "running", "completed"):
                    self._finish_routine(run, "unknown" if state == "unknown" else "failed", True)
                    continue
                if state == "completed":
                    run.waiting = None
                    run.stop_scopes.clear()
            grant = grants.get(run.principal)
            status = self.authority.routine_status(run.cmd)
            artifact = f"artifact:{run.record['id'].removeprefix('routine:')}"
            if (
                grant is None
                or "refused" in status
                or self.executor.monotonic() >= run.until_ms
                or any(
                    step["do"] == "check"
                    and "cal" in step
                    and self.state.calibration_changed(step["producer"], step["cal"])
                    for step in run.record["steps"]
                )
                or self.artifacts.installed_routine(run.principal, artifact, run.record["digest"])
                is None
            ):
                self._lose_routine(run)
                continue
            while (
                run.next_ms <= self.executor.monotonic()
                and run.cmd in self._runs
                and run.waiting is None
            ):
                if self.executor.monotonic() >= run.until_ms:
                    self._lose_routine(run)
                    break
                if run.index == len(run.record["steps"]):
                    self._finish_routine(run, "completed", False)
                    break
                self._step_routine(run, grant)

    def _step_routine(self, run: Run, grant: Grant) -> None:
        index = run.index
        step = run.record["steps"][index]
        cmd = step_cmd(run.cmd, index)
        mode = step["do"]
        if mode == "stop":
            stopped = self.executor.request(
                run.principal,
                grant,
                {
                    "action": "stop",
                    "scope": step["scope"],
                    "cmd": cmd,
                },
            )
            if stopped.get("state") != "safe":
                self._finish_routine(
                    run, "unknown" if stopped.get("state") == "unknown" else "failed", True
                )
                return
        if mode != "write":
            progress = self.authority.routine_step(run.cmd, index)
            if "retry_after_ms" in progress:
                run.next_ms = self.executor.monotonic() + int(progress["retry_after_ms"])
                return
            if "refused" in progress:
                if mode == "check" and progress["refused"].get("field") == "check":
                    self._finish_routine(run, "cancelled", step["else"] == "stop")
                else:
                    self._lose_routine(run)
                return
            run.index += 1
        else:
            progress = self.authority.routine_ready(run.cmd, index)
            if "retry_after_ms" in progress:
                run.next_ms = self.executor.monotonic() + int(progress["retry_after_ms"])
                return
            if "refused" in progress:
                self._lose_routine(run)
                return
            run.index += 1
            thing, _, ref = step["target"].rpartition("/")
            link = self.drivers.links.get(thing)
            remaining = run.until_ms - self.executor.monotonic()
            if remaining <= 0:
                self._lose_routine(run)
                return
            if link is None or ref not in link.description["actions"]:
                self._finish_routine(run, "failed", True)
                return
            action = link.description["actions"][ref]
            run.stop_scopes.add(f"{thing}/{action['nm:stop']}")
            result = self.executor.request(
                run.principal,
                grant,
                {
                    "action": "request",
                    "target": step["target"],
                    "args": step_args(step, run.inputs),
                    "cmd": cmd,
                    "expect_boot": link.session.boot,
                    "expect_rev": link.rev,
                    "expires_ms": min(60000, remaining),
                    **({"occurrence": run.occurrence} if run.occurrence else {}),
                },
                routine={
                    "origin": "routine",
                    "rule": run.rule,
                    "approval": run.approvals[step["target"]],
                    "routine": run.record,
                    "step": index,
                    "run": run.cmd,
                    "inputs": run.inputs,
                },
                deadline_ms=min(run.until_ms, self.executor.monotonic() + 60000),
            )
            state = result.get("state")
            if state in ("running", "accepted"):
                run.waiting = cmd
            elif state == "completed":
                run.stop_scopes.clear()
            elif result.get("refused", {}).get("field") == "liveness":
                run.stop_scopes.discard(f"{thing}/{action['nm:stop']}")
                self._lose_routine(run)
            else:
                self._finish_routine(
                    run, "unknown" if state == "unknown" else "failed", state == "unknown"
                )

    def _stop_routines(self, scope: str, *, confirmed: bool = True) -> None:
        thing, _, domain = scope.rpartition("/")
        link = self.drivers.links.get(thing)
        if link is None:
            return
        targets = {
            f"{thing}/{ref}"
            for ref, action in link.description["actions"].items()
            if domain in ("all", action["nm:stop"])
        }
        for run in list(self._runs.values()):
            if targets & self._routine_targets(run.record):
                if confirmed:
                    run.stop_scopes = {
                        item
                        for item in run.stop_scopes
                        if item != scope and not (domain == "all" and item.startswith(f"{thing}/"))
                    }
                self._finish_routine(run, "cancelled", True)

    def _lose_routine(self, run: Run) -> None:
        self._finish_routine(run, "cancelled", run.record["on_loss"] == "stop")

    def _finish_routine(self, run: Run, state: str, stop: bool) -> None:
        self._runs.pop(run.cmd, None)
        self._closed_runs.add(run.cmd)
        if stop:
            for index, scope in enumerate(sorted(run.stop_scopes)):
                thing, _, domain = scope.rpartition("/")
                if thing in self.drivers.links:
                    self.drivers.call(
                        thing, "stop", {"scope": domain, "cmd": step_cmd(run.cmd, 16 + index)}
                    )
        if self.journal.quarantined:
            return  # the device stop above is independent of recording the outcome
        try:
            if run.waiting is not None:
                self.executor.settle_command_boot(run.waiting)
                child = self.executor.command(run.waiting)
                if child is None or child.get("state") == "unknown":
                    state = "unknown"
            self.executor.routine_outcome(
                run.principal,
                run.grant,
                run.cmd,
                run.record["id"],
                state,
                next(iter(run.approvals.values())),
            )
        except sqlite3.Error:
            self._recovered = False  # a later tick will mark the journalled parent unknown

    def _propose_acting(
        self, principal: str, grant: Grant, proposal: dict[str, Any]
    ) -> Mapping[str, object]:
        """Journal a rule that acts and queue its exact digest at the console (SP-20)."""
        target = proposal["effect"]["then"]["target"]
        if check(proposal, acting=True) or proposal["author"] != principal:
            return self._refused("propose", {}, refusal("denied", "never", field="rule"))
        prior = self._rules().get(proposal["id"])
        if prior is not None and prior["author"] != principal:  # another's record
            return self._refused("propose", {}, refusal("denied", "never", field="id"))
        if target not in [e["target"] for e in grant["effects"]]:
            return self._refused("propose", {}, refusal("denied", "after_owner", field="target"))
        inputs: list[Input] = []
        for item in proposal["inputs"]:
            pinned = self.state.pin_calibration(item)
            if pinned is None:
                return self._refused("propose", {}, refusal("prereq", "never", field="cal"))
            inputs.append(pinned)
        revision = self._revision(proposal["id"])
        rule = self._save(proposal | {"inputs": inputs, "revision": revision, "state": "proposed"})
        if prior is not None and prior["digest"] != rule["digest"]:
            # A changed measurement cannot continue the old condition's hold. _rule_timing
            # still restores the last firing from the journal for the cooldown check.
            self._timing.pop(rule["id"], None)
            self._usable.pop(rule["id"], None)
        self.authority.ask("rule", "act", principal, target, rule)
        asked = {"principal": principal, "digest": rule["digest"]}
        self.journal.append("asked", asked, key=rule["id"])
        message = f"Approve act rule {rule['id']}"
        if requires_replay(rule, self._rule_action(target)):
            message = f"Run nm_routine test for {rule['id']} before console approval"
        self.attention.approval_needed(rule["id"], message, grant["route"])
        result = {"action": "propose", "journal_rev": self.journal.head(), "id": rule["id"]}
        return result | {
            "digest": rule["digest"],
            "state": "proposed",
            "where": "console",
            "rule": rule,
        }

    def _retune(self, rule: Rule, params: Mapping[str, Any]) -> Mapping[str, object]:
        """SP-21: change tuned values inside the approved ranges; the digest stays the same."""
        if params["digest"] != rule["digest"]:
            return self._refused(
                "retune", params, refusal("stale_revision", "never", field="digest")
            )
        ranges = rule.get("tunable", {})
        for name, value in params["tuned"].items():
            if name not in ranges or not ranges[name]["min"] <= value <= ranges[name]["max"]:
                fields = {"value": value, "bound": ranges.get(name, "not tunable")}
                return self._refused(
                    "retune", params, refusal("out_of_range", "never", field=name, **fields)
                )
        tuned = rule.get("tuned", {}) | params["tuned"]
        saved = self._save(dict(rule) | {"tuned": tuned})
        self._retime(cast(Rule, saved))
        result = {"action": "retune", "journal_rev": self.journal.head(), "id": rule["id"]}
        return result | {"digest": saved["digest"], "state": saved["state"], "tuned": tuned}

    def calibrate(
        self, principal: str, ref: str, points: Sequence[tuple[float, float]]
    ) -> Mapping[str, object]:
        """Calibrate a raw ref; built facts become unknown and rules on the old one suspend."""
        self._grant(principal, "setup")
        suspended = self.commissioning.calibration_suspensions(ref, self.state.calibration(ref))
        cal, _ = self.state.commit_calibration(ref, points, records=suspended)
        return {"cal": cal, "journal_rev": self.journal.head()}

    def setup(self, principal: str, params: Mapping[str, object]) -> Mapping[str, object]:
        """Commission inputs and inspect installation checks within the setup grant."""
        grant = self._grant(principal, "setup")
        return self.commissioning.call(grant, params)

    # Acting.

    def request(
        self, principal: str, params: Mapping[str, Any], deadline_ms: int | None = None
    ) -> Mapping[str, object]:
        """`nm_request`: the only call that starts an effect, through the one executor.

        `deadline_ms` is the monotonic deadline the MCP server took at ingress (check 5).
        """
        if params.get("action") == "stop":
            grant = self._stop_grants.get(principal)
        else:
            self.authority.seen(principal)
            grant = self.grant(principal)
        if params.get("action") == "run_routine" and not errors(params, "tools/nm_request.json"):
            try:
                return self._run_routine(principal, grant, params)
            except sqlite3.Error:
                data = refusal("fault", "later", field="journal", retry_after_ms=1000)
                return {
                    "cmd": params["cmd"],
                    "refused": data,
                    "receipt": "rcpt:none",
                    "journal_rev": 0,
                }
        result = self.executor.request(principal, grant, params, deadline_ms=deadline_ms)
        if params.get("action") == "stop" and result.get("state") in (
            "safe",
            "stopping",
            "not_reached",
            "unknown",
        ):
            self._stop_routines(str(params["scope"]), confirmed=result["state"] == "safe")
        return result

    # Notes: polling, deliveries and runs. The ledger keeps the five facts apart (section 5.5).

    def webhook_route(self, principal: str, url: str) -> str | None:
        """Resolve an owner-registered endpoint allowed by the principal's live grant."""
        grant = self.grant(principal)
        if grant is None or "observe" not in grant["scopes"] or not grant["purchase_isolated"]:
            return None
        return next(
            (
                str(route["id"])
                for route in self.authority.routes(url)
                if route["id"] in grant["attention"]["routes"]
                and route["delivery"] == "webhook"
                and route["purchase_isolated"]
            ),
            None,
        )

    def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: Sequence[str] = (),
        objective: str | None = None,
        limit: int = 100,
    ) -> Mapping[str, object]:
        """The poll route: the principal's notes after a cursor, logged as retrieved (SP-10).

        The channel shim and webhook delivery poll here on the server's own clock, so a poll is
        not a tool call and records no liveness (SP-24): only the agent's calls keep it alive.
        """
        grant = self._grant(principal, "observe", call=False)
        rev = self.journal.head()
        if cursor is None:  # from now: nothing yet
            return {"notes": [], "cursor": f"j{rev}", "more": False, "gap": False}
        after = self._after({"cursor": cursor})
        start = self.journal.floor() - 1 if after is None else after
        found: list[tuple[int, Note]] = []
        with self.journal.note_entries(start, rev) as entries:
            for entry in entries:
                note = as_note(entry)
                wanted = not kinds or note["kind"] in kinds
                if objective is not None and note.get("objective") != objective:
                    wanted = False
                if wanted and self._sees(principal, grant, entry):  # its route and every subject
                    found.append((entry.rev, note))
                    # One more visible note proves there is a next page. Hidden notes never count.
                    if len(found) == limit + 1:
                        break
        page = found[:limit]
        if page:
            ids = [note["id"] for _, note in page]
            self.journal.append("retrieval", {"principal": principal, "notes": ids}, key=principal)
        last = page[-1][0] if len(found) > limit else self.journal.head()
        notes = [note for _, note in page]
        return {
            "notes": notes,
            "cursor": f"j{last}",
            "more": len(found) > limit,
            "gap": after is None,
        }

    def deliverable(self, principal: str, note_id: str, webhook_route: str | None = None) -> bool:
        """Recheck before each delivery attempt: a live grant, the route and every subject the
        note names, and purchase isolation."""
        if not self.journal.check():
            return False
        grant = self.grant(principal)
        entry = self.journal.last("note", note_id)
        if grant is None or entry is None or not self._sees(principal, grant, entry):
            return False
        if "status" in entry.body:
            return self.attention.status_deliverable(grant, entry, webhook_route)
        origin = entry.body["note"]["origin"]
        if entry.body["note"]["kind"] == "wake":
            route = self.attention.route(entry.body["route"])
            if route is None or route["delivery"] == "read" or not route["purchase_isolated"]:
                return False
        # SP-30: a note from a sensor starts a model turn only under a purchase-isolated principal.
        return grant["purchase_isolated"] or origin not in ("sensor", "schedule")

    def record_delivery(self, note_id: str, subscription: str, attempt: int, status: str) -> None:
        """One delivery attempt to one subscription."""
        body = {"id": f"dlv:{note_id}:{subscription}:{attempt}", "note": note_id, "status": status}
        self.journal.append("delivery", body | {"subscription": subscription}, key=note_id)

    def record_run(self, note_id: str, run: str | None) -> None:
        """A run is `seen` only from a host-reported run id; otherwise it stays unknown."""
        body = {"note": note_id, "run": run, "state": "seen" if run else "unknown"}
        self.journal.append("run", body, key=note_id)

    # The loop.

    def tick(self) -> list[Note]:
        """Read what is due, take events, build facts, evaluate armed rules, end collapses."""
        try:
            if not self.journal.check():
                for run in list(self._runs.values()):
                    self._lose_routine(run)
                return []
            return self._tick()
        except OSError:
            # An authority RPC can fail at any point in the tick. Release every routine
            # before trying again, while device stops still work on a paired serial link.
            for run in list(self._runs.values()):
                self._lose_routine(run)
            return []

    def _tick(self) -> list[Note]:
        now = self.clock()
        reconnected = self.drivers.reconnect()
        self._check_loss_projection()
        for thing in reconnected:
            self._read_at.pop(thing, None)
        for thing in reconnected if self._recovered else self.drivers.links:
            for domain in self.drivers.links[thing].latched:
                self._stop_routines(f"{thing}/{domain}")
        self.evidence_store.prune()
        for thing, link in self.drivers.links.items():
            props: dict[str, Any] = link.description["properties"]
            if not props:
                if isinstance(link.session, SerialSession) and thing not in reconnected:
                    self.drivers.health(thing)  # an output-only link still needs a loss probe
                continue
            period = 1000 * min(
                (int(p["nm:fresh"]["period_s"]) for p in props.values() if "nm:fresh" in p),
                default=1,
            )
            last = self._read_at.get(thing)
            if last is None or now < last or now - last >= period:
                self._read_at[thing] = now
                self._ingest(thing, link, self.drivers.call(thing, "read", {"refs": list(props)}))
                if link.lost and link.auto_reconnect:
                    if not link.loss_pending:
                        link.loss_pending = not self._link_unavailable(link, known_only=False)
                    self._check_loss_projection()
        for thing, notice in self.drivers.poll():
            if notice.method == "report":
                self._ingest(thing, self.drivers.links[thing], Result(0, notice.params))
            else:
                self.executor.event(thing, notice.params)
                if notice.params.get("kind") == "stop" and notice.params.get("latched"):
                    self.commissioning.note_stop(thing, self.drivers.links[thing], notice.params)
                    self._stop_routines(f"{thing}/{notice.params['scope']}")
        self._check_loss_projection()
        for cmd in sorted(self._closed_runs):
            self.authority.routine_end(cmd)
            self._closed_runs.remove(cmd)
        if not self._recovered:
            installed_grants = self._refresh_grants()
            self.executor.recover(installed_grants)
            for entry in self.journal.entries(kinds=("routine_run",)):
                cmd = str(entry.key)
                outcome = self.executor.command(cmd)
                if cmd not in self._runs and (
                    outcome is None or outcome.get("state") == "accepted"
                ):
                    principal = str(entry.body["principal"])
                    ident = f"routine:{str(entry.body['routine']).removeprefix('artifact:')}"
                    self.executor.routine_outcome(
                        principal,
                        installed_grants.get(principal),
                        cmd,
                        ident,
                        "unknown",
                        str(entry.body["approval"]) if "approval" in entry.body else None,
                    )
            self._recovered = True
        elif self.executor.reconcile:  # a receipt storage refused while serving
            self.executor.recover(self._refresh_grants())
        self.executor.settle_commands(reconnected)
        self.executor.finish_recovery()
        invalidated = self.artifacts.tick(self.state)
        for objective in self._objectives().values():  # `expires` ends a job (5.3)
            if objective["state"] in ("active", "paused") and _past(objective["expires"], now):
                self._save(dict(objective) | {"state": "expired"})
        for objective in self._objectives().values():
            if objective["state"] == "active":
                try:
                    self.state.build(objective)
                except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                    # A shape journalled before propose checked it (ValueError covers
                    # BuilderError): pause it, so neither this loop nor a restart meets it again.
                    self._save(dict(objective) | {"state": "paused"})
        notes: list[Note] = []
        grants = self._refresh_grants()
        for rule in self._rules().values():
            if rule["state"] in ("armed", "paused", "tested", "proposed") and (
                any((i["ref"], i["producer"]) in invalidated for i in rule["inputs"])
                or self._model_blind(rule)
                or (
                    rule["state"] == "armed"
                    and "then" in rule["effect"]
                    and not _past(rule["expires"], now)
                    and not self._reviewed_replay(rule, rule.get("approval", ""))
                )
                or (
                    (rule["state"] == "armed" or "then" in rule["effect"])
                    and self._calibration_changed(rule)
                )
            ):
                self._save(dict(rule) | {"state": "suspended"})
                self._timing.pop(rule["id"], None)
                continue
            if "then" in rule["effect"] and rule["state"] in ("proposed", "tested"):
                approval = self._approval(rule, "act")  # SP-20: armed by the owner's approval
                if approval is not None:
                    rule = cast(
                        Rule, self._save(dict(rule) | {"state": "armed", "approval": approval})
                    )
            grant = grants.get(rule["author"])
            if rule["state"] == "armed" and grant is not None:
                notes += self._evaluate(rule, grant, now)
        self._step_routines(grants)
        current = list(grants.values())
        notes += self.attention.close_collapses(current)
        return notes + self.attention.scheduled_status(current, self.state.latest)

    def _link_unavailable(self, link: Link, *, known_only: bool = True) -> bool:
        if self.journal.quarantined:
            return False
        try:
            self.state.link_unavailable(link.description, link.simulated, known_only=known_only)
        except sqlite3.Error:
            return False
        return True

    def _check_loss_projection(self) -> None:
        if any(link.loss_pending for link in self.drivers.links.values()):
            raise OSError("the journal could not record a link loss. Retry after storage recovers")

    def _ingest(self, thing: str, link: Link, reply: object) -> None:
        if isinstance(reply, Result) and "pack" in reply.result:
            sample: Mapping[str, Any] = reply.result
            if (
                errors(sample, "methods.schema.json", "samples")
                or sample["boot"] != link.session.boot
            ):
                return
            specs = link.description["properties"]
            names = [
                item["n"]
                for key in ("pack", "claims", "captures", "unknown")
                for item in sample.get(key, ())
            ]
            if len(set(names)) != len(names) or any(name not in specs for name in names):
                return
            was_lost = link.lost
            if not self.drivers.confirm_read(link):
                return
            observed = self.drivers.sample_ms(
                thing, cast(int, sample["tick"]), solicited=reply.id != 0
            )
            facts = self.state.ingest(
                link.description,
                sample,
                observed,
                link.simulated,
                lambda tick: self.drivers.sample_ms(thing, tick),
                after_ms=link.fresh_after_ms,
                # A solicited scalar sample happens after the handshake even if both
                # operations share one tick. Independently timestamped frames must be newer.
                after_handshake_read=reply.id != 0 and not was_lost,
            )
            captures: dict[str, dict[str, Any]] = {
                item["n"]: item for item in sample.get("captures", [])
            }
            grants = self.authority.grants() if captures else []
            for fact in facts:
                if fact["fact"] in captures and fact["value"] is not None:
                    capture = captures[fact["fact"]]
                    frame = self.drivers.sample_ms(thing, capture["frame"])
                    self.evidence_store.remember(
                        fact,
                        capture,
                        str(sample["boot"]),
                        frame,
                        grants,
                    )

    def _model_blind(self, rule: Rule) -> bool:
        return any(
            (fact := self.state.latest(item["ref"])) is not None
            and fact["state"] == "blind"
            and fact.get("why") in ("model_health", "model_replaced")
            for item in rule["inputs"]
        )

    def _evaluate(self, rule: Rule, grant: Grant, now: int) -> list[Note]:
        """Step one armed rule; a firing becomes a note, or, for an acting rule, a request."""
        if parse_iso(rule["expires"]) <= now:
            self._save(dict(rule) | {"state": "expired"})
            return []
        subject = grant["subjects"][0] if grant["subjects"] else None
        if "schedule" in rule:
            note = self.attention.summarize(rule, grant, self._note_facts(rule))
            return [note] if note else []
        facts = {i["id"]: f for i in rule["inputs"] if (f := self.state.latest(i["ref"]))}
        values = current_values(rule, facts, now)
        if values:
            self._usable[rule["id"]] = now
        armed_at = self.journal.last("rule", rule["id"])
        last_usable = self._usable.get(rule["id"], armed_at.at if armed_at else now)
        blind = self.attention.blind(rule, grant, last_usable, subject)
        timing = self._rule_timing(rule)
        true = holds(
            rule.get("condition", {}), values, rule.get("tuned", {}), input_units(rule, facts)
        )
        step = timing.step(now, true, self._blanked(rule, grant, now))
        if step is None:
            return [blind] if blind else []
        then = rule["effect"].get("then")
        if then is not None and step == "fire":
            self._act(rule, then, grant)
            return [blind] if blind else []
        note = self.attention.occurrence(rule, grant, step, subject, self._note_facts(rule))
        return [n for n in (blind, note) if n is not None]

    def _calibration_changed(self, rule: Rule) -> bool:
        if "then" in rule["effect"]:
            # Also catches pre-upgrade records with no pin on a now-calibrated input.
            return any(self.state.pin_calibration(item) != item for item in rule["inputs"])
        return any(
            "cal" in item and self.state.calibration_changed(item["ref"], item["cal"])
            for item in rule["inputs"]
        )

    def _act(self, rule: Rule, then: Then, grant: Grant) -> None:
        """An acting rule fired: one bounded request through the same executor (SP-17)."""
        n = self.journal.count("occurrence", rule["id"]) + 1
        occ = f"occ:{rule['id'].removeprefix('rule:')}-{n:04d}"
        self.journal.append(
            "occurrence",
            {
                "id": occ,
                "rule": rule["id"],
                "route": grant["route"],
                "objective": rule.get("objective"),
                "state": "fired",
            },
            key=rule["id"],
        )
        if "routine" in then:
            thing = then["target"].rpartition("/")[0]
            self._run_routine(
                rule["author"],
                grant,
                {
                    "action": "run_routine",
                    "routine": then["routine"],
                    "digest": self.artifacts.installed_routine_digest(thing),
                    "cmd": step_cmd(occ, 17),
                },
                rule=rule,
                occurrence=occ,
            )
            return
        link = self.drivers.links.get(then["target"].rpartition("/")[0])
        params: dict[str, Any] = {
            "action": "request",
            "target": then["target"],
            "args": then.get("args", {}),
            # A digest of the whole occurrence id: unique per firing and a valid cmd for any id.
            "cmd": f"rule-{digest(occ.encode())[7:47]}",
            "expect_boot": link.session.boot if link else "none",
            "expect_rev": link.rev if link else 0,
            "expires_ms": 5000,
            "occurrence": occ,
        }
        if "objective" in rule:
            params["objective"] = rule["objective"]
        self.executor.request(rule["author"], grant, params, rule=rule)

    def _blanked(self, rule: Rule, grant: Grant, now: int) -> bool:
        """No wake from an input coupled to an output the same principal just drove."""
        blanking = max(rule.get("blanking_ms", 0), grant["attention"].get("min_blanking_ms", 0))
        refs = {item["ref"] for item in rule["inputs"]}
        for entry in self.journal.entries(kinds=("receipt",)):
            if entry.at < now - blanking or entry.body["principal"] != rule["author"]:
                continue
            thing, _, ref = str(entry.body["target"]).rpartition("/")
            link = self.drivers.links.get(thing)
            action: dict[str, Any] = link.description["actions"].get(ref, {}) if link else {}
            if (
                "outcome" in entry.body
                and {f"{thing}/{c}" for c in action.get("nm:couples", ())} & refs
            ):
                return True
        return False

    def _note_facts(self, rule: Rule) -> list[NoteFact]:
        made: list[NoteFact] = []
        for item in rule["inputs"]:
            fact = self.state.latest(item["ref"])
            if fact is not None:
                made.append(_note_fact(fact))
        return made

    def _propose(
        self, principal: str, grant: Grant, params: Mapping[str, Any]
    ) -> Mapping[str, object]:
        proposal: dict[str, Any] = params["objective"]
        if (late := self._late(proposal)) is not None:
            return self._refused("propose", params, late)
        if proposal["author"] != principal or not set(proposal["subjects"]) <= set(
            grant["subjects"]
        ):
            return self._refused(
                "propose", params, refusal("denied", "after_owner", field="objective.subjects")
            )
        stored_objectives, stored_rules = self._index()  # once: nothing is saved in this loop
        for ident in [proposal["id"], *(rule["id"] for rule in params.get("rules", []))]:
            prior: Mapping[str, Any] | None = stored_objectives.get(ident) or stored_rules.get(
                ident
            )
            if prior is not None and prior["author"] != principal:  # another's record
                return self._refused("propose", params, refusal("denied", "never", field="id"))
        for item in proposal["maintain"]:
            if item["builder"] not in BUILDERS:
                return self._refused(
                    "propose",
                    params,
                    refusal(
                        "unsupported", "never", field="maintain.builder", value=item["builder"]
                    ),
                )
        # Each builder's needs, checked here so a tick never meets a shape it cannot build.
        follows = False
        sources = [("objective.sources", ref) for ref in proposal["sources"]]
        for item in proposal["maintain"]:
            item_params: dict[str, Any] = item.get("params", {})
            of, span = item_params.get("of"), item_params.get("span_s")
            if (
                ("of" in item_params and not isinstance(of, str))
                or (item["builder"] != "window@1" and of is None and not proposal["sources"])
                or (
                    item["builder"] == "window@1"
                    and (
                        (of is None and not follows)
                        or not isinstance(span, int)
                        or isinstance(span, bool)
                        or span <= 0
                    )
                )
            ):
                return self._refused(
                    "propose", params, refusal("denied", "never", field="maintain", value=item)
                )
            if of is not None and item["builder"] != "window@1":
                sources.append(("maintain.params.of", of))
            follows = True
        for field, ref in sources:  # a builder copies its source under the objective's subject
            if self._source_subject(ref) not in grant["subjects"]:
                return self._refused(
                    "propose", params, refusal("denied", "after_owner", field=field, value=ref)
                )
        for rule in params.get("rules", []):
            if (
                check(rule, acting=False)
                or rule["author"] != principal
                or rule.get("objective", proposal["id"]) != proposal["id"]
            ):
                return self._refused(
                    "propose", params, refusal("denied", "never", field=rule["id"])
                )
        objective = self._save(
            proposal | {"revision": self._revision(proposal["id"]), "state": "proposed"}
        )
        rules = [
            self._save(rule | {"revision": self._revision(rule["id"]), "state": "proposed"})
            for rule in params.get("rules", [])
        ]
        result: dict[str, Any] = {
            "action": "propose",
            "journal_rev": self.journal.head(),
            "objective": objective,
            "rules": rules,
        }
        armed = self._armed_count(principal)
        needs: list[dict[str, str]] = []
        for rule in rules:
            mode, reasons = arm_mode(cast(Rule, rule), grant, armed, self.clock())
            if mode == "console":
                needs.append(
                    {
                        "id": rule["id"],
                        "digest": rule["digest"],
                        "where": "console",
                        "reason": "; ".join(reasons),
                    }
                )
        if needs:
            result["needs_approval"] = needs
        return result

    def _source_subject(self, ref: str) -> str | None:
        """The subject a source serves: a property's `nm:site.subject` or a `subject/fact` key."""
        if not ref.startswith("urn:nm:thing:"):
            subject, slash, _ = ref.partition("/")
            return subject if slash else None
        thing, _, name = ref.rpartition("/")
        link = self.drivers.links.get(thing)
        prop = None if link is None else link.description["properties"].get(name)
        if link is None or prop is None:
            return None
        return prop.get("nm:site", {}).get("subject", link.description["nm:site"]["installation"])

    def _late(self, proposal: Mapping[str, Any]) -> dict[str, Any] | None:
        """Refuse an objective whose `expires` is not a time, or has already passed (5.3)."""
        try:
            past = parse_iso(proposal["expires"]) <= self.clock()
        except (ValueError, OverflowError):
            return refusal("denied", "never", field="objective.expires")
        return refusal("expired", "never", field="objective.expires") if past else None

    def _test(self, grant: Grant, rule: Rule, params: Mapping[str, Any]) -> Mapping[str, object]:
        if not rule["id"].startswith("rule:"):
            return self._refused("test", params, refusal("unsupported", "never", field="id"))
        now = self.clock()
        start = since(params.get("replay_since", REPLAY_SINCE), now)
        history = {item["ref"]: self._history(item["ref"]) for item in rule["inputs"]}
        then = rule["effect"].get("then")
        if then is not None:  # outputs inhibited: a replay only counts what would have started
            limit = then["max_starts_per_day"]
            action = self._rule_action(then["target"])
            if action and "args" in then:
                try:
                    cost = hold_cost(action, then["args"], action["nm:limits"]["max_window_ms"])
                except (TypeError, ValueError, OverflowError):
                    return self._refused("test", params, refusal("denied", "never", field="args"))
                if cost > 0 and "on_ms_per_day" in then["max_total"]:
                    limit = min(limit, then["max_total"]["on_ms_per_day"] // cost)
            ran = replay(rule, history, start, now, lambda at: False, (limit, limit))
            missing = [
                item["id"]
                for item in rule["inputs"]
                if item["kind"] == "measured" and item["id"] not in ran.usable_inputs
            ]
            passed = ran.samples > 0 and ran.collapsed == 0 and not missing
            verdict = {"from": iso(ran.start_ms), "until": iso(ran.end_ms), "samples": ran.samples}
            verdict |= {"fired": ran.fired, "would_exceed_budget": ran.collapsed > 0}
            verdict |= {"outputs_inhibited": True, "passed": passed}
            if missing:
                verdict["reasons"] = [f"No usable measured sample for {name}" for name in missing]
            entry = self.journal.append(
                "acting_replay", {"digest": record_digest(rule), "replay": verdict}, key=rule["id"]
            )
            self.authority.ask(
                "rule",
                "act",
                grant["principal"],
                then["target"],
                rule,
                replay=verdict,
                replay_rev=entry.rev,
                replay_entry=entry.digest,
            )
            result = {"action": "test", "journal_rev": entry.rev, "id": rule["id"]}
            return result | {"digest": rule["digest"], "state": rule["state"], "replay": verdict}
        attention = grant["attention"]
        wakes = (attention["wakes_per_hour"], attention["wakes_per_day"])
        ran = replay(rule, history, start, now, lambda at: self._blanked(rule, grant, at), wakes)
        mode, reasons = arm_mode(rule, grant, self._armed_count(rule["author"]), now)
        passed = ran.samples > 0 and ran.collapsed == 0 and mode != "blocked"
        verdict: dict[str, Any] = {
            "from": iso(ran.start_ms),
            "until": iso(ran.end_ms),
            "samples": ran.samples,
            "fired": ran.fired,
            "suppressed": ran.suppressed,
            "collapsed": ran.collapsed,
            "would_exceed_budget": ran.collapsed > 0,
            "passed": passed,
            "arm_mode": mode,
        }
        if reasons:
            verdict["reasons"] = reasons
        self.journal.append(
            "replay",
            {"digest": rule["digest"], "passed": passed, "replay": verdict},
            key=rule["id"],
        )
        if passed and rule["state"] == "proposed":
            rule = cast(Rule, self._save(dict(rule) | {"state": "tested"}))
        return {
            "action": "test",
            "journal_rev": self.journal.head(),
            "id": rule["id"],
            "digest": rule["digest"],
            "state": rule["state"],
            "replay": verdict,
        }

    def _arm(
        self,
        principal: str,
        grant: Grant,
        record: Mapping[str, Any],
        digest: str,
        action: str = "arm",
    ) -> Mapping[str, object]:
        params = {"id": record["id"]}
        if digest != record["digest"]:
            return self._refused(
                action,
                params,
                refusal(
                    "stale_revision", "never", field="digest", value=digest, bound=record["digest"]
                ),
            )
        if record["id"].startswith("obj:"):
            return self._status(action, self._save(dict(record) | {"state": "active"}))
        rule = cast(Rule, record)
        if self._calibration_changed(rule):
            return self._refused(action, params, refusal("prereq", "never", field="cal"))
        if (bad_unit := unit_conflict(rule, self.state.latest)) is not None:
            return self._refused(action, params, refusal("bad_unit", "never", **bad_unit))
        if self._model_blind(rule):
            return self._refused(
                action, params, refusal("prereq", "later", field="health", retry_after_ms=1000)
            )
        tested = self.journal.last("replay", rule["id"])
        if tested is None or tested.body["digest"] != digest or not tested.body["passed"]:
            return self._refused(action, params, refusal("prereq", "never", field="replay"))
        tell = rule["effect"].get("tell")
        if tell is not None and tell["level"] == "wake":
            route = self.attention.route(tell.get("route", grant["route"]))
            if route is None or route["delivery"] == "read" or not route["purchase_isolated"]:
                return self._refused(
                    action, params, refusal("denied", "after_owner", field="route")
                )
        mode, reasons = arm_mode(rule, grant, self._armed_count(principal), self.clock())
        if mode == "blocked":
            return self._refused(
                action,
                params,
                refusal("denied", "after_owner", field="attention", value="; ".join(reasons)),
            )
        approval = "grant"
        if mode == "console":
            found = self._approval(rule, "watch")
            if found is None:
                tell = rule["effect"].get("tell", {})
                self.authority.ask(
                    "rule",
                    "watch",
                    principal,
                    tell.get("route", grant["route"]),
                    rule,
                    replay=tested.body.get("replay") if tested else None,
                )
                self.journal.append(
                    "asked", {"principal": principal, "digest": digest}, key=rule["id"]
                )
                self.attention.approval_needed(
                    rule["id"], f"Approve watch rule {rule['id']}", grant["route"]
                )
                return self._refused(
                    action, params, refusal("denied", "after_owner", field="approval")
                )
            approval = found
        self._retime(rule)
        return self._status(
            action, self._save(dict(rule) | {"state": "armed", "approval": approval})
        )

    def _rule_timing(self, rule: Rule) -> Timing:
        """A rule's timing. A new one starts its cooldown at the rule's last occurrence in the
        journal, so neither a restart nor arming again starts a firing early (SP-17)."""
        timing = self._timing.get(rule["id"])
        if timing is None:
            timing = self._timing[rule["id"]] = Timing.of(rule)
            last = self.journal.last("occurrence", rule["id"])
            timing.last_fire = last.at if last is not None else None
        return timing

    def _retime(self, rule: Rule) -> None:
        """Take a rule's current hold and cooldown, keeping its episode and last firing."""
        timing, fresh = self._rule_timing(rule), Timing.of(rule)
        timing.hold_ms, timing.cooldown_ms = fresh.hold_ms, fresh.cooldown_ms
        timing.after_clear_ms = fresh.after_clear_ms

    def _rule_action(self, target: str) -> Mapping[str, Any] | None:
        thing, _, ref = target.rpartition("/")
        link = self.drivers.links.get(thing)
        return link.description["actions"].get(ref) if link else None

    def _reviewed_replay(self, rule: Rule, approval: str) -> bool:
        """Bind the approval to this gateway's exact, verified journal entry, also on restart."""
        then = rule["effect"].get("then")
        if not then or not requires_replay(rule, self._rule_action(then["target"])):
            return True
        review = self.authority.rule_replay(approval)
        if not review or review["subject_digest"] != record_digest(rule):
            return False
        rev = review["replay_rev"]
        entries = self.journal.entries(rev - 1, rev, ("acting_replay",), rule["id"])
        return (
            bool(entries)
            and entries[0].digest == review["replay_entry"]
            and entries[0].body
            == {
                "digest": review["subject_digest"],
                "replay": review["replay"],
            }
        )

    def _approval(
        self, rule: Rule, scope: str, approvals: Sequence[dict[str, Any]] | None = None
    ) -> str | None:
        """A live console approval of exactly this rule's digest."""
        now = self.clock()
        for approval in self.authority.approvals() if approvals is None else approvals:
            if (
                approval["kind"] == "rule"
                and approval["scope"] == scope
                and approval.get("principal") == rule["author"]
                and approval["subject"] == rule["id"]
                and approval["subject_digest"] == record_digest(rule)
                and "revoked" not in approval
                and not _past(approval["expires"], now)
                and (scope != "act" or self._reviewed_replay(rule, approval["id"]))
            ):
                return str(approval["id"])
        return None

    def _status(self, action: str, record: Mapping[str, Any]) -> Mapping[str, object]:
        result: dict[str, Any] = {
            "action": action,
            "journal_rev": self.journal.head(),
            "id": record["id"],
            "digest": record["digest"],
            "state": record["state"],
        }
        kind = {"obj": "objective", "routine": "routine"}.get(record["id"].split(":", 1)[0], "rule")
        result[kind] = record
        if "approval" in record:
            result["approval"] = record["approval"]
        return result

    def _refused(
        self, action: str, params: Mapping[str, Any], data: dict[str, Any]
    ) -> Mapping[str, object]:
        result: dict[str, Any] = {
            "action": action,
            "journal_rev": self.journal.head(),
            "refused": data,
        }
        if isinstance(params.get("id"), str):
            result["id"] = params["id"]
        return result

    def _save(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """Journal a record's new state, with its digest recomputed from its content."""
        saved = dict(record) | {"digest": record_digest(record)}
        kind = {"obj": "objective", "routine": "routine"}.get(saved["id"].split(":", 1)[0], "rule")
        self.journal.append(kind, saved, key=saved["id"])
        return saved

    def _revision(self, ident: str) -> int:
        objectives, rules = self._index()
        current = objectives.get(ident) or rules.get(ident)
        return 1 if current is None else int(current["revision"]) + 1

    def _objectives(self) -> dict[str, Objective]:
        return dict(self._index()[0])

    def _rules(self) -> dict[str, Rule]:
        return dict(self._index()[1])

    def _armed_count(self, principal: str) -> int:
        return sum(
            1
            for r in self._index()[1].values()
            if r["author"] == principal and r["state"] == "armed"
        )

    def _index(self) -> tuple[dict[str, Objective], dict[str, Rule]]:
        """Bring the index level with the journal, reading only the entries added since.

        Any entry may write a record (setup suspends rules directly), so the index reads new
        entries rather than trusting `_save` alone. If the last entry read has gone or changed
        (a batch rolled back) or retention moved the floor, it is read again from the start."""
        head, floor = self.journal.head(), self.journal.floor()
        mark = self._indexed
        if mark is None or mark[0] != floor or mark[1] > head or self._sig(mark[1]) != mark[2]:
            self._objective_index, self._rule_index, after = {}, {}, 0
        else:
            after = mark[1]
        for e in self.journal.entries(after, head, kinds=("objective", "rule")):
            if e.kind == "objective":
                self._objective_index[cast(str, e.key)] = cast(Objective, e.body)
            else:
                self._rule_index[cast(str, e.key)] = cast(Rule, e.body)
        self._indexed = (floor, head, self._sig(head))
        return self._objective_index, self._rule_index

    def _sig(self, rev: int) -> str | None:
        found = self.journal.entries(rev - 1, rev)
        return found[0].sig if found else None

    def _history(self, ref: str) -> list[Fact]:
        key = None if ref.startswith("urn:") else ref
        facts = [
            cast(Fact, e.body | {"journal_rev": e.rev})
            for e in self.journal.entries(kinds=("fact",), key=key)
        ]
        return [f for f in facts if key is not None or f["producer"] == ref]

    def _grant(
        self, principal: str, scope: Scope, *, call: bool = True, diagnostic: bool = False
    ) -> Grant:
        """The live grant a read needs; `call` records an authenticated tool call (liveness)."""
        if call:
            self.authority.seen(principal)
        grant = self.grant(principal)
        if grant is None or scope not in grant["scopes"]:
            raise ScopeError(f"{principal} holds no live grant with scope {scope}")
        if not diagnostic and not self.journal.check():
            raise OSError(UNVERIFIED)
        return grant

    def _after(self, params: Mapping[str, Any]) -> int | None:
        """The revision a cursor or time names, or `None` when retention has cut it (SP-11)."""
        if "cursor" in params:
            text = str(params["cursor"])
            if not text.startswith("j") or not text[1:].isdigit():
                return None
            after = int(text[1:])
        else:
            moment = since(str(params["since"]), self.clock())
            earlier = [e.rev for e in self.journal.entries() if e.at < moment]
            after = earlier[-1] if earlier else self.journal.floor() - 1
        return after if after >= self.journal.floor() - 1 else None

    def _left(self, grant: Grant) -> dict[str, Any]:
        effects: list[dict[str, Any]] = []
        # A narrower grant may retain its configured limits without permission to start.
        allowed = grant["effects"] if "act" in grant["scopes"] else []
        keys = sorted({effect["budget_key"] for effect in allowed})
        starts_by_key: dict[str, int] = {}
        if keys:
            starts_by_key = self.authority.transport.call(
                {"op": "output_starts", "budget_keys": keys}
            )["starts"]
        for effect in allowed:
            starts = starts_by_key[effect["budget_key"]]
            line: dict[str, Any] = {
                "target": effect["target"],
                "starts_left": max(0, effect["max_starts_per_day"] - starts),
            }
            if "armed" in effect:
                line["armed_until"] = effect["armed"]["until"]
            effects.append(line)
        return {"wakes_today": self.attention.wakes_today(grant["route"]), "effects": effects}

    def _pending(self, principal: str) -> list[dict[str, str]]:
        """What this principal asked the console for that has not been approved yet."""
        approvals = self.authority.approvals()
        approved = {a["subject_digest"] for a in approvals}
        rules = self._rules()
        records = rules | {str(e.key): e.body for e in self.journal.entries(kinds=("routine",))}
        asked = {
            str(e.key): e.body["digest"]
            for e in self.journal.entries(kinds=("asked",))
            if e.body["principal"] == principal
        }
        waiting: list[dict[str, str]] = []
        for ident, identity in asked.items():
            record = records.get(ident)
            if not record or record["digest"] != identity:
                continue
            rule = rules.get(ident)
            if rule and "then" in rule["effect"]:
                # A legacy approval with no rehearsal must not hide the new review.
                if rule["state"] not in ("proposed", "tested") or self._approval(
                    rule, "act", approvals
                ):
                    continue
            elif identity in approved:
                continue
            kind = "routine" if ident.startswith("routine:") else "rule"
            waiting.append({"kind": kind, "subject": ident, "where": "console"})
        return waiting

    def _subject_line(self, subject: str) -> str:
        facts = self.state.snapshot(subject=subject)
        parts = [
            f"{f['fact']} {f['value']}{' ' + f['unit'] if 'unit' in f else ''}, {f['state']}"
            for f in facts
        ]
        return "; ".join(parts) or "no facts yet"


def _past(expires: object, now: int) -> bool:
    """Whether an expiry time has passed; one that is not a time has passed too."""
    try:
        return parse_iso(str(expires)) <= now
    except (ValueError, OverflowError):
        return True


def _subjects(link: Link) -> set[str]:
    """The subjects a thing serves: its installation and each property's own subject."""
    description = link.description
    installation = description["nm:site"]["installation"]
    properties: dict[str, Any] = description.get("properties", {})
    return {installation} | {
        p.get("nm:site", {}).get("subject", installation) for p in properties.values()
    }


def grant_change(old: Grant, new: Grant) -> str:
    """Name a grant revision's scope change and the tools it gives or takes away."""
    before, after = set(old["scopes"]), set(new["scopes"])
    words = f"Your grant changed from revision {old['revision']} to {new['revision']}."
    removed = [scope for scope in old["scopes"] if scope not in after]
    added = [scope for scope in new["scopes"] if scope not in before]
    if removed:
        lost = [
            entry["name"]
            for entry in read_json("registry/tools.json")["tools"]
            if before & set(entry["scopes"]) and not after & set(entry["scopes"])
        ]
        refused = ""
        if lost:
            refused = f", so {' and '.join(lost)} {'is' if len(lost) == 1 else 'are'} refused"
        words += (
            f" It no longer includes the {' and '.join(removed)} scope{'s' * (len(removed) > 1)}"
            f"{refused}."
        )
        if "act" in removed and "stop" in after:
            words += " Only action stop remains available on nm_request."
        if "stop" in removed and "act" in after:
            words += " The act scope still allows nm_request action stop."
        words += " Ask the owner; only the console can change this."
    if added:
        words += f" It now includes {' and '.join(added)}."
    if not removed and not added:
        words += " Its scopes are unchanged; read nm_describe what=grant for the rest."
    return words


def _thing_line(link: Link) -> dict[str, Any]:
    description = link.description
    refs = [*description.get("properties", {}), *description.get("actions", {})]
    return {
        "id": description["id"],
        "title": description["title"],
        "health": link.health,
        "attest": description["nm:site"]["attest"],
        "refs": refs,
        "boot": link.session.boot,
        "rev": link.rev,
    }


def _note_fact(fact: Fact) -> NoteFact:
    made = NoteFact(
        subject=fact["subject"], fact=fact["fact"], value=fact["value"], state=fact["state"]
    )
    if "unit" in fact:
        made["unit"] = fact["unit"]
    if fact.get("world_text"):
        made["world_text"] = True
    return made


def _log_line(entry: Entry) -> dict[str, Any]:
    """One `nm_observe` log entry: receipts, notes, deliveries, retrievals and runs.

    A dry run's receipt is listed as a receipt with `state` `dry`, and its reason if refused.
    """
    line: dict[str, Any] = {
        "kind": "receipt" if entry.kind == "dry_run" else entry.kind,
        "id": "",
        "journal_rev": entry.rev,
        "at": iso(entry.at),
    }
    if "principal" in entry.body:  # whose call it records: a receipt, dry run or retrieval
        line["principal"] = entry.body["principal"]
    if entry.kind in ("receipt", "dry_run"):
        receipt = as_receipt(entry)
        line |= {"id": receipt["id"], "cmd": receipt["cmd"], "target": receipt["target"]}
        if "refused" in receipt:
            line["refused"] = receipt["refused"]["reason"]
        if entry.kind == "dry_run":
            line["state"] = "dry"
        elif "refused" not in receipt:
            line["state"] = receipt["outcome"]["state"]
    elif entry.kind == "note":
        note = as_note(entry)
        line |= {"id": note["id"], "note": note}
    elif entry.kind == "delivery":
        line |= {"id": entry.body["id"], "state": entry.body["status"]}
    else:
        line |= {"id": f"{entry.kind[:3]}:{entry.rev:04d}"}
        if entry.kind == "run":
            line["state"] = entry.body["state"]
    return line
