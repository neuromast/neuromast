"""The authority service's checks before it signs: grants, supervision, windows and totals.

`Service` in `authority.py` builds on this class. It holds no device keys.
"""

import json
from collections.abc import Mapping
from typing import Any, cast

from jsonschema import Draft202012Validator

from ..contract.args import ArgsError, canonical_args, check_args
from ..contract.authority import Challenge
from ..contract.ticks import diff
from .authority_catalogue import DAY_TOTALS, WINDOW_TOTALS, tunable
from .authority_catalogue import SELF_ENDING as SELF_ENDING
from .authority_routines import RoutineEvidence, RoutineProgress
from .authority_supervision import Supervision
from .holds import HOLD_TYPES, hold_cost
from .records import Grant, errors, record_digest, refusal
from .routines import inputs_for, producers, step_args, step_cmd, within_approval
from .rules import requires_replay
from .times import DAY_MS, Clock, iso, parse_iso

CALL_FRESH_MS = 5000
CLASSES = ("benign", "damaging", "injurious")


class Budget(Supervision):
    """The checks run before each signature, from this service's own records."""

    monotonic: Clock
    direct_account_isolated: bool
    _programs: dict[str, set[str]]
    _routine_runs: dict[str, RoutineProgress]
    _routine_evidence: RoutineEvidence

    def _last_call(self, principal: str) -> int | None:
        raise NotImplementedError  # `Service._last_call`, beside the clock epoch

    def _call_age(self, principal: str, start: int, now: int) -> int:
        raise NotImplementedError  # `Service._call_age`, beside the clock epoch

    def _call_fresh_ms(self) -> int:
        raise NotImplementedError  # `Service` resolves the authority module binding

    def _armed_window(self, armed: Mapping[str, Any], now: int) -> tuple[str, int, int]:
        raise NotImplementedError  # `Service` resolves the authority module binding

    def _checks(
        self, message: Mapping[str, Any], challenge: Challenge | None = None
    ) -> dict[str, Any]:
        """Recheck authority-owned grants, supervision and counts before signing."""
        cmd, target, principal = (str(message[k]) for k in ("cmd", "target", "principal"))
        renewal = bool(message.get("renew"))
        try:
            args = check_args(message["args"])
        except ArgsError:
            return {"refused": refusal("denied", "never", "authority", field="args")}
        thing_ref, _, ref = target.rpartition("/")
        thing = self._get("things", thing_ref)
        grant = self._grant(principal)
        now = self.clock()
        if (
            thing is None
            or ref not in thing["actions"]
            or grant is None
            or "act" not in grant["scopes"]
            or parse_iso(grant["expires"]) <= now
            or "revoked" in grant
        ):
            return {"refused": refusal("denied", "after_owner", "authority", field="grant")}
        effect = next((e for e in grant["effects"] if e["target"] == target), None)
        action: dict[str, Any] = thing["actions"][ref]
        site: dict[str, Any] = action["nm:site"]
        held = action["nm:type"] in HOLD_TYPES
        if (
            effect is None
            or effect["budget_key"] != site["budget_key"]
            or CLASSES.index(site["class"]) > CLASSES.index(effect["class_max"])
        ):
            return {"refused": refusal("denied", "after_owner", "authority", field="target")}
        if self._void(target):
            return {"refused": refusal("denied", "after_owner", "authority", field="nm:site")}
        # Check both before issuing a challenge and again before signing it. A previous
        # process cannot use the new gateway's gesture, even for an alias of this output.
        generation, phase = self._generation(site["budget_key"])
        if generation is not None and generation != message.get("generation"):
            return {
                "refused": refusal("denied", "after_owner", "authority", field="gateway_generation")
            }
        if phase == "recovering":
            return {
                "refused": refusal(
                    "prereq", "later", "authority", field="gateway_recovery", retry_after_ms=1000
                )
            }
        if (held and not effect["holds"]) or (renewal and not held):
            return {"refused": refusal("denied", "after_owner", "authority", field="holds")}
        if site["class"] == "injurious":
            # SP §7.3: an injurious output is never held by an agent, and a self-ending step needs
            # a permit per action inside a rated hardware function. No permit is built, so none
            # is signed, as for rules and routines.
            return {"refused": refusal("denied", "after_owner", "authority", field="class")}
        # DC-1: two aliases of one physical output are busy together and spend one tally.
        aliases = self._aliases(site["budget_key"])
        marks = ",".join("?" * len(aliases))
        if self.db.execute(
            "SELECT 1 FROM output_tally o JOIN admission_life a USING (id) "
            f"WHERE o.target IN ({marks}) AND a.deadline IS NOT NULL AND "
            "(o.principal != ? OR EXISTS (SELECT 1 FROM revocation_waits w WHERE w.seq = a.seq))",
            (*aliases, principal),
        ).fetchone():
            return {
                "refused": refusal(
                    "busy", "later", "authority", field="target", retry_after_ms=1000
                )
            }
        limits = action["nm:limits"]
        window = limits["max_window_ms"]
        if refused := _args_refused(action, args):
            return refused
        on_ms = hold_cost(action, args, window)
        if on_ms < 0:
            fields = {"field": "for_ms", "value": on_ms, "bound": 0}
            return {"refused": refusal("out_of_range", "never", "authority", **fields)}
        if renewal:
            if self.db.execute("SELECT 1 FROM routine_charges WHERE id = ?", (cmd,)).fetchone():
                return {"refused": refusal("denied", "never", "authority", field="routine")}
            previous = self.db.execute(
                "SELECT boot, end FROM output_tally o JOIN admission_life a USING (id) "
                "WHERE target = ? AND principal = ? AND cmd = ? AND a.deadline > ? "
                "AND a.refused = 0 AND on_ms > 0 ORDER BY a.seq DESC LIMIT 1",
                (target, principal, cmd, self.monotonic()),
            ).fetchone()
            if previous is None or (challenge is not None and previous[0] != challenge.boot):
                return {"refused": refusal("expired", "never", "authority", field="cmd")}
            on_ms = 0 if challenge is None else diff(challenge.end, int(previous[1]))
            if challenge is not None and on_ms <= 0:
                return {
                    "refused": refusal("expired", "new_admission", "authority", field="adm.end")
                }
        if action["nm:type"] == "run" and args.get("op") == "start":
            program = args.get("program")
            if not isinstance(program, str) or program not in self._programs.get(target, set()):
                return {"refused": refusal("denied", "after_owner", "authority", field="program")}
        origin = message.get("origin")
        if origin == "direct" and not self.direct_account_isolated:
            return {"refused": refusal("denied", "after_owner", "authority", field="authority")}
        supervised = (
            phase == "ready"
            or held
            or site["class"] != "benign"
            or (origin == "direct" and action["nm:type"] not in SELF_ENDING)
        )
        present = self._presence_at(principal, target)
        until = parse_iso(grant["expires"])
        live_until = None
        if supervised:
            now_mono = self.monotonic()
            if present is None or not present <= now_mono < present + site["on_loss"]["within_ms"]:
                if challenge is None:
                    self._queue_presence(principal, target)
                return {"refused": refusal("denied", "after_owner", "authority", field="liveness")}
            live_until = present + site["on_loss"]["within_ms"] - limits["settle_ms"]
        if origin == "rule":
            found = self._rule_checks(message, target, action, on_ms, now)
        elif origin == "routine":
            if action["nm:type"] == "run" or renewal:
                return {"refused": refusal("denied", "never", "authority", field="routine")}
            found = self._routine_checks(message, target, action, grant, on_ms, now)
            if message.get("rule") is not None and "refused" not in found:
                parent = self._rule_checks(message, target, action, on_ms, now)
                if "refused" in parent:
                    return parent
                found["rule_key"] = parent["key"]
                found["until"] = min(found["until"], parent["until"])
            if "refused" not in found:
                found["until"] -= limits["settle_ms"]
                if "live_until" in found:
                    live_until = min(
                        found["live_until"] - limits["settle_ms"],
                        live_until if live_until is not None else 2**63,
                    )
        elif origin == "direct" and supervised:
            found = {"key": f"presence:{target}:{now // DAY_MS}"}
        elif origin == "direct":
            found = self._window_checks(grant, effect, on_ms, now)
        else:
            return {"refused": refusal("denied", "never", "authority", field="origin")}
        if "refused" in found:
            return found
        starts, spent = self._output_totals(aliases, now)
        if not renewal and starts >= effect["max_starts_per_day"]:
            return {
                "refused": refusal(
                    "over_budget",
                    "after_owner",
                    "authority",
                    field="max_starts_per_day",
                    value=starts + 1,
                    bound=effect["max_starts_per_day"],
                )
            }
        for name, bound in effect["max_total"].items():
            total = spent + on_ms
            if name not in DAY_TOTALS:
                return {"refused": refusal("denied", "after_owner", "authority", field=name)}
            if total > bound:
                return {
                    "refused": refusal(
                        "over_budget",
                        "after_owner",
                        "authority",
                        field=name,
                        value=total,
                        bound=bound,
                    )
                }
        return {
            "key": found["key"],
            "until": min(until, found.get("until", until)),
            "max_window_ms": window,
            "on_ms": on_ms,
            "args": args,
            "renew": renewal,
            "settling": limits["settle_ms"],
            **({"live_until": live_until} if live_until is not None else {}),
            **({"recovered_key": site["budget_key"]} if phase == "ready" else {}),
            **{k: found[k] for k in ("routine_run", "routine_target", "rule_key") if k in found},
        }

    def _window_checks(
        self, grant: Grant, effect: Mapping[str, Any], on_ms: int, now: int
    ) -> dict[str, Any]:
        """SP-24: a direct request on a route that cannot prove a model needs an armed window."""
        armed: dict[str, Any] | None = effect.get("armed")
        if grant["liveness"] == "observed":
            # An observed route would need the observer's own evidence; none is built yet.
            return {"refused": refusal("denied", "after_owner", "authority", field="liveness")}
        if armed is None:
            return {"refused": refusal("denied", "after_owner", "authority", field="armed")}
        approval = self._get("approvals", armed["approval"])
        if (
            approval is None
            or approval["kind"] != "direct_window"
            or approval["principal"] != grant["principal"]
            or approval["target"] != effect["target"]
            or approval["scope"] != "act"
            or approval["subject"] != grant["id"]
            or approval["subject_digest"] != record_digest(grant)
            or "revoked" in approval
        ):
            return {
                "refused": refusal("denied", "after_owner", "authority", field="armed.approval")
            }
        key, start, until = self._armed_window(armed, now)
        until = min(until, parse_iso(approval["expires"]))
        if now < start:
            return {"refused": refusal("denied", "after_owner", "authority", field="armed.from")}
        if now > until:
            fields = {"field": "armed.until", "value": iso(now), "bound": iso(until)}
            return {"refused": refusal("denied", "after_owner", "authority", **fields)}
        if self.db.execute("SELECT 1 FROM shut WHERE key = ?", (key,)).fetchone():
            fields = {"field": "armed.idle_close_s", "bound": armed["idle_close_s"]}
            return {"refused": refusal("denied", "after_owner", "authority", **fields)}
        if self._call_age(grant["principal"], start, now) > self._call_fresh_ms():
            fields = {"field": "liveness", "retry_after_ms": 0}
            return {"refused": refusal("denied", "later", "authority", **fields)}
        found = self._totals(key, on_ms, armed["max_starts"], armed["max_total"], "armed")
        return found or {"key": key, "until": until}

    def _rule_checks(
        self,
        message: Mapping[str, Any],
        target: str,
        action: Mapping[str, Any],
        on_ms: int,
        now: int,
        *,
        check_totals: bool = True,
    ) -> dict[str, Any]:
        """An acting rule: the approval of its exact digest, its ranges and its totals."""
        rule: dict[str, Any] = message["rule"]
        if errors(rule, "rule.schema.json") or not self._rule_allowed(rule, action):
            return {"refused": refusal("denied", "after_owner", "authority", field="approval")}
        approval = self._get("approvals", str(rule.get("approval")))
        then = rule["effect"].get("then", {})
        if (
            approval is None
            or approval["kind"] != "rule"
            or approval["scope"] != "act"
            or approval["subject"] != rule["id"]
            or approval["principal"] != message["principal"]
            or rule["author"] != message["principal"]
            or approval["subject_digest"] != record_digest(rule)
            or approval["target"] != target
            or approval["class"] != action["nm:site"]["class"]
            or then.get("target") != target
            or "revoked" in approval
            or parse_iso(approval["expires"]) <= now
            or parse_iso(rule["expires"]) <= now
        ):
            return {"refused": refusal("denied", "after_owner", "authority", field="approval")}
        # SP-21: an approval stored with ranges for any other effect retunes nothing.
        ranges: dict[str, Any] = approval.get("tunable", {}) if tunable(action) else {}
        for name, value in rule.get("tuned", {}).items():
            if name not in ranges or not ranges[name]["min"] <= value <= ranges[name]["max"]:
                fields = {"value": value, "bound": ranges.get(name, "not tunable")}
                return {
                    "refused": refusal("out_of_range", "never", "authority", field=name, **fields)
                }
        if message["origin"] == "routine":
            pinned = self.db.execute(
                "SELECT digest FROM rule_routines WHERE approval = ?", (approval["id"],)
            ).fetchone()
            if pinned is None or pinned[0] != record_digest(message["routine"]):
                return {"refused": refusal("denied", "after_owner", "authority", field="routine")}
        elif then.get("args") != message["args"]:
            return {"refused": refusal("denied", "after_owner", "authority", field="args")}
        key = f"rule:{approval['id']}:{now // DAY_MS}"
        limits = approval["max_total"]
        found = (
            self._totals(key, on_ms, approval["max_starts_per_day"], limits, "approval")
            if check_totals
            else {}
        )
        if (
            not found
            and requires_replay(rule, action)
            and self.reviewed_rule_replay(approval["id"]) is None
        ):
            return {"refused": refusal("denied", "after_owner", "authority", field="replay")}
        return found or {
            "key": key,
            "until": min(parse_iso(approval["expires"]), parse_iso(rule["expires"])),
        }

    def _routine_start(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Reserve a run identity before any step. An authority restart never resumes it."""
        denied = _routine_refused("approval")
        cmd, principal = message.get("cmd"), message.get("principal")
        raw_record, raw_inputs, raw_approvals, raw_rule = (
            message.get(k) for k in ("routine", "inputs", "approvals", "rule")
        )
        if (
            not isinstance(cmd, str)
            or not isinstance(principal, str)
            or not isinstance(raw_record, dict)
            or not isinstance(raw_inputs, dict)
            or not isinstance(raw_approvals, dict)
            or (raw_rule is not None and not isinstance(raw_rule, dict))
        ):
            return denied
        routine = cast(dict[str, Any], raw_record)
        values = cast(dict[str, object], raw_inputs)
        approvals = cast(dict[str, str], raw_approvals)
        rule = cast(dict[str, Any] | None, raw_rule)
        if (
            errors(routine, "routine.schema.json")
            or routine["author"] != principal
            or routine["state"] not in ("tested", "approved")
            or routine["digest"] != record_digest(routine)
            or (rule is not None and errors(rule, "rule.schema.json"))
        ):
            return denied
        targets = {s["target"] for s in routine["steps"] if s["do"] == "write"}
        grant = self._grant(principal)
        if grant is None or not targets or approvals.keys() != targets:
            return denied
        try:
            selected = inputs_for(routine, values)
        except ValueError:
            return denied
        now = self.clock()
        elapsed = self.monotonic()
        for active in list(self._routine_runs.values()):
            self._routine_live(active, now)
        run = RoutineProgress(
            cmd,
            principal,
            (grant["route"], grant["liveness"]),
            routine,
            selected,
            approvals,
            rule,
            elapsed + routine["max_run_ms"],
        )
        if refused := self._routine_live(run, now):
            return refused
        inserted = self.db.execute(
            "INSERT OR IGNORE INTO routine_runs VALUES (?, ?, ?, ?, ?)",
            (cmd, routine["digest"], principal, json.dumps(selected, sort_keys=True), now),
        )
        if inserted.rowcount != 1:
            return {"refused": refusal("command_conflict", "never", "authority", field="cmd")}
        self._routine_runs[cmd] = run
        return {}

    def _routine_live(self, run: RoutineProgress, now: int) -> dict[str, Any]:
        """Recheck all pinned approvals, grants, and route liveness while the run is open."""
        elapsed = self.monotonic()
        grant = self._grant(run.principal)
        problem: dict[str, Any] = {}
        if elapsed >= run.until or parse_iso(run.record["expires"]) <= now:
            problem = {"refused": refusal("expired", "never", "authority", field="run")}
        elif (
            grant is None
            or "act" not in grant["scopes"]
            or "revoked" in grant
            or parse_iso(grant["expires"]) <= now
            or (grant["route"], grant["liveness"]) != run.route
        ):
            problem = _routine_refused("grant")
        elif run.rule is None and not self.direct_account_isolated:
            problem = _routine_refused("authority")
        elif run.rule is None and not self._routine_call_live(run.principal):
            problem = _routine_refused("liveness")
        else:
            for target in run.approvals:
                action = self._action(target)
                if action is None or self._routine_terms(run, target, action, grant, now) is None:
                    problem = _routine_refused("approval")
                    break
                if run.rule is None and run.route[1] not in ("host_asserted", "transport"):
                    # This build has no model-exchange observer. An observed/owner
                    # route needs verified local presence instead.
                    present = self._presence_at(run.principal, target)
                    if present is None or not (
                        0 <= elapsed - present < action["nm:site"]["on_loss"]["within_ms"]
                    ):
                        problem = _routine_refused("liveness")
                        break
                if run.rule is not None:
                    parent = self._rule_checks(
                        {
                            "principal": run.principal,
                            "origin": "routine",
                            "rule": run.rule,
                            "routine": run.record,
                        },
                        target,
                        action,
                        0,
                        now,
                        check_totals=False,
                    )
                    if "refused" in parent:
                        problem = parent
                        break
        if problem:
            self._routine_runs.pop(run.cmd, None)
        return problem

    def _routine_call_live(self, principal: str) -> bool:
        last = self._last_call(principal)
        return last is not None and 0 <= self.monotonic() - last < self._call_fresh_ms()

    def _routine_terms(
        self, run: RoutineProgress, target: str, action: Mapping[str, Any], grant: Grant, now: int
    ) -> dict[str, Any] | None:
        site = action["nm:site"]
        effect = next((e for e in grant["effects"] if e["target"] == target), None)
        approval = self._get("approvals", run.approvals[target])
        measured = producers(run.record)
        if (
            effect is None
            or effect["budget_key"] != site["budget_key"]
            or CLASSES.index(site["class"]) > CLASSES.index(effect["class_max"])
            or (action["nm:type"] in HOLD_TYPES and not effect["holds"])
            or self._void(target)
            or action["nm:type"] == "run"
            or approval is None
            or approval["kind"] != "routine"
            or approval["scope"] != "act"
            or approval["principal"] != run.principal
            or approval["subject"] != run.record["id"]
            or approval["subject_digest"] != run.record["digest"]
            or approval["target"] != target
            or approval["class"] != site["class"]
            or site["class"] == "injurious"  # no per-run hold-to-run permit
            or (
                site["class"] == "damaging"
                and site["enforcer"] != "instrument"
                and not site["enforcer"].startswith("guard:")
            )
            or approval.get("producers", []) != measured
            or any(item["producer"] not in grant["attention"]["inputs"] for item in measured)
            or "revoked" in approval
            or parse_iso(approval["expires"]) <= now
            or not within_approval(run.inputs, approval)
        ):
            return None
        return approval

    def _routine_status(self, cmd: str) -> dict[str, Any]:
        run = self._routine_runs.get(cmd)
        return _routine_refused("run") if run is None else self._routine_live(run, self.clock())

    def _routine_progress(self, cmd: str, index: int, *, write: bool) -> dict[str, Any]:
        """Advance a non-write step, or report whether a write can request admission."""
        if refused := self._routine_status(cmd):
            return refused
        run = self._routine_runs[cmd]
        if index != run.step or index >= len(run.record["steps"]):
            return _routine_refused("step")
        step = run.record["steps"][index]
        mode = step["do"]
        if write != (mode == "write"):
            return _routine_refused("step")
        now = self.monotonic()
        if mode == "wait":
            due = run.wait_until
            if due is None:
                due = max(now, run.prior_until) + int(step["ms"])
                run.wait_until = due
                run.next_call_at = due
            if now < due:
                return {"retry_after_ms": due - now}
            run.wait_until = None
        elif mode in ("check", "write") and now < run.prior_until:
            return {"retry_after_ms": run.prior_until - now}
        elif mode == "write":
            if not self._routine_write_live(run):
                return {"retry_after_ms": 1}
            return {}
        elif mode == "check" and not self._routine_evidence.sample(step):
            self._routine_runs.pop(cmd, None)
            return _routine_refused("check")
        elif (
            mode == "stop"
            and index + 1 < len(run.record["steps"])
            and not self._routine_evidence.stopped(step["scope"])
        ):
            self._routine_runs.pop(cmd, None)
            return _routine_refused("stop")
        run.step += 1
        return {}

    def _routine_write_live(self, run: RoutineProgress) -> bool:
        if run.rule is not None or run.next_call_at is None:
            return True
        last = self._last_call(run.principal)
        if last is None or last < run.next_call_at:
            return False
        return run.route[1] in ("host_asserted", "transport") or all(
            (present := self._presence_at(run.principal, target)) is not None
            and present >= run.next_call_at
            for target in run.approvals
        )

    def _routine_checks(
        self,
        message: Mapping[str, Any],
        target: str,
        action: Mapping[str, Any],
        grant: Grant,
        on_ms: int,
        now: int,
    ) -> dict[str, Any]:
        """Bind each admission to the next approved step and charge the run independently."""
        denied = _routine_refused("approval")
        index, cmd = message.get("step"), message.get("run")
        raw_record, raw_inputs = message.get("routine"), message.get("inputs")
        if (
            not isinstance(raw_record, dict)
            or not isinstance(raw_inputs, dict)
            or not isinstance(cmd, str)
        ):
            return denied
        routine = cast(dict[str, Any], raw_record)
        values = cast(dict[str, object], raw_inputs)
        run = self._routine_runs.get(cmd)
        if run is None:
            return denied
        try:
            selected = inputs_for(routine, values)
            if (
                routine["digest"] != run.record["digest"]
                or record_digest(routine) != run.record["digest"]
                or selected != run.inputs
                or message.get("rule") != run.rule
                or message["principal"] != run.principal
                or message.get("approval") != run.approvals.get(target)
                or type(index) is not int
                or index != run.step
                or index >= len(run.record["steps"])
                or message["cmd"] != step_cmd(cmd, index)
            ):
                return denied
            step = run.record["steps"][index]
            if (
                step["do"] != "write"
                or step["target"] != target
                or canonical_args(step_args(step, selected)) != canonical_args(message["args"])
            ):
                return denied
        except (ValueError, KeyError, TypeError):
            return denied
        if refused := self._routine_live(run, now):
            return refused
        elapsed = self.monotonic()
        if elapsed < run.prior_until:
            return _routine_refused("step")
        if not self._routine_write_live(run):
            return _routine_refused("liveness")
        if run.prior_write is not None:
            completed = self._routine_evidence.completed(run.prior_write)
            if completed is False or (completed is None and action["nm:site"]["class"] != "benign"):
                return _routine_refused("prior_write")
            if completed is True:
                run.prior_write = None
        approval = self._routine_terms(run, target, action, grant, now)
        if approval is None:
            return denied
        routine = run.record
        day = now // DAY_MS
        key = f"routine:{approval['id']}:{day}"
        charged = self.db.execute(
            "SELECT COALESCE(SUM(on_ms), 0) FROM routine_charges WHERE run=?", (cmd,)
        ).fetchone()[0]
        if charged + on_ms > routine["max_cost"].get("on_ms", 0):
            return {
                "refused": refusal(
                    "over_budget",
                    "never",
                    "authority",
                    field="max_cost.on_ms",
                    value=charged + on_ms,
                    bound=routine["max_cost"].get("on_ms", 0),
                )
            }
        counted = self.db.execute(
            "SELECT 1 FROM routine_targets WHERE cmd=? AND approval=? AND day=?",
            (cmd, approval["id"], day),
        ).fetchone()
        runs = self.db.execute(
            "SELECT COUNT(*) FROM routine_targets WHERE approval=? AND day=?",
            (approval["id"], day),
        ).fetchone()[0]
        if counted is None and runs >= approval["max_starts_per_day"]:
            return {
                "refused": refusal(
                    "over_budget",
                    "after_owner",
                    "authority",
                    field="max_starts_per_day",
                    value=runs + 1,
                    bound=approval["max_starts_per_day"],
                )
            }
        total = self._totals(key, on_ms, 2**63 - 1, approval["max_total"], "approval")
        last = self._last_call(run.principal) if run.rule is None else None
        return total or {
            "key": key,
            **({"live_until": last + self._call_fresh_ms()} if last is not None else {}),
            "until": min(
                now + run.until - elapsed,
                parse_iso(approval["expires"]),
                parse_iso(routine["expires"]),
            ),
            "routine_run": cmd,
            "routine_target": (cmd, approval["id"], day),
        }

    def _output_totals(self, aliases: list[str], now: int) -> tuple[int, int]:
        """Starts and on-time over the last day, including any outstanding admissions."""
        marks = ",".join("?" * len(aliases))
        starts, spent = self.db.execute(
            "SELECT COALESCE(SUM(1-renewal), 0), COALESCE(SUM(on_ms), 0) "
            "FROM output_tally o JOIN admission_life a USING (id) "
            f"WHERE target IN ({marks}) AND (at >= ? OR a.deadline IS NOT NULL)",
            (*aliases, now - DAY_MS),
        ).fetchone()
        return int(starts), int(spent)

    def _totals(
        self, key: str, on_ms: int, max_starts: int, max_total: Mapping[str, int], where: str
    ) -> dict[str, Any] | None:
        """This service's own count and total for one window or approval-day."""
        starts, spent = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(on_ms), 0) FROM tally WHERE key = ?", (key,)
        ).fetchone()
        if starts >= max_starts:
            fields = {"field": f"{where}.max_starts", "value": starts + 1, "bound": max_starts}
            return {"refused": refusal("over_budget", "after_owner", "authority", **fields)}
        for name, bound in max_total.items():
            if name not in (WINDOW_TOTALS if where == "armed" else DAY_TOTALS):
                return {"refused": refusal("denied", "after_owner", "authority", field=name)}
            if spent + on_ms > bound:
                fields = {"field": f"{where}.max_total.{name}", "value": spent + on_ms}
                return {
                    "refused": refusal(
                        "over_budget", "after_owner", "authority", **fields, bound=bound
                    )
                }
        return None


def _args_refused(action: Mapping[str, Any], args: Mapping[str, Any]) -> dict[str, Any] | None:
    """SP-31: check `args` against the installed action's input, not the gateway's word."""
    raw = action.get("input")
    if not isinstance(raw, dict):
        return {"refused": refusal("bad_unit", "never", "authority", field="args")}
    schema = cast(dict[str, Any], raw)
    if action["nm:type"] != "run":
        schema = schema | {"additionalProperties": False}
    found: Any = next(cast(Any, Draft202012Validator(schema)).iter_errors(dict(args)), None)
    if found is None:
        if action["nm:type"] in SELF_ENDING and "for_ms" not in args:
            return {"refused": refusal("bad_unit", "never", "authority", field="for_ms")}
        return None
    path = list(found.absolute_path)
    member = str(path[0]) if path else "args"
    if found.validator == "required":
        member = next((n for n in found.validator_value if n not in args), "args")
    if found.validator in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "enum"):
        fields = {"field": member, "value": found.instance, "bound": found.validator_value}
        return {"refused": refusal("out_of_range", "never", "authority", **fields)}
    return {"refused": refusal("bad_unit", "never", "authority", field=member)}


def _routine_refused(field: str) -> dict[str, Any]:
    return {"refused": refusal("denied", "after_owner", "authority", field=field)}


def armed_window(armed: Mapping[str, Any], now: int) -> tuple[str, int, int]:
    """Today's armed window: its tally key, start and end. A daily repeat ends at `through`."""
    start, until = parse_iso(armed["from"]), parse_iso(armed["until"])
    if armed.get("repeat") != "daily":
        return f"window:{armed['approval']}:0", start, until
    last_day = window_days(armed, start)
    day = min(max(0, (now - start) // DAY_MS), last_day)
    if day == last_day:  # past the series: a window that has already ended
        return f"window:{armed['approval']}:end", start, start - 1
    return f"window:{armed['approval']}:{day}", start + day * DAY_MS, until + day * DAY_MS


def window_days(armed: Mapping[str, Any], start: int) -> int:
    """The count of UTC calendar days an armed window permits."""
    if armed.get("repeat") != "daily":
        return 1
    return parse_iso(armed["through"]) // DAY_MS - start // DAY_MS + 1
