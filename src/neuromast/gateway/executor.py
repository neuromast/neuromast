"""The one executor: every route to an effect passes the same checks, in the same order (SP-17).

A stop goes ahead of everything. Otherwise: (1) stop latch; (2) principal; (3) grant;
(4) command identity; (5) request age and liveness; (6) units and limits; (7) approval;
(8) preconditions and direction; (9) the budget reservation, journalled; (10) the authority
service's own checks and signature; (11) the device, which runs its own order. The first
failure gives a refusal with no effect, and every request leaves a receipt (section 7.6).
"""

import operator
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence, Set
from typing import Any, Literal, cast

from jsonschema import Draft202012Validator

from ..contract.args import ArgsError, canonical_args, check_args
from ..contract.canonical import digest
from ..contract.messages import Error, Result
from ..contract.ticks import diff, wrap
from .admission import AdapterSession, AuthorityClient, adapter_reply
from .authority_budget import CLASSES
from .driver_host import DriverHost, Link, Reply, SerialSession
from .holds import HOLD_TYPES, hold_cost
from .journal import Entry, Journal
from .local_socket import NotSent
from .records import Fact, Grant, Rule, errors, refusal
from .times import DAY_MS, Clock, iso, parse_iso

Check = Literal[
    "stop_latch",
    "principal",
    "grant",
    "command_identity",
    "liveness",
    "limits",
    "approval",
    "preconditions",
    "reservation",
    "authority",
    "device",
]
ORDER: tuple[Check, ...] = (
    "stop_latch",
    "principal",
    "grant",
    "command_identity",
    "liveness",
    "limits",
    "approval",
    "preconditions",
    "reservation",
    "authority",
    "device",
)
SELF_ENDING = ("pulse", "show")
PREREQS = ("stop_tested",)
OPEN_COMMANDS = ("accepted", "running", "unknown")
EVENT_MOVES: dict[str, tuple[str, ...]] = {
    "accepted": ("running", "completed", "failed", "cancelled"),
    "running": ("completed", "failed", "cancelled"),
    "unknown": ("running", "completed", "failed", "cancelled"),
}
"""The states a node's event may move a command to, from each state it may still leave."""
NO_GRANT = {"id": "grant:none", "digest": digest(b""), "route": "route:none", "liveness": "owner"}
COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "eq": operator.eq,
    "ne": operator.ne,
    "ge": operator.ge,
    "gt": operator.gt,
}


def monotonic_ms() -> int:
    """Milliseconds on the monotonic clock, for request deadlines; never the wall clock."""
    return time.monotonic_ns() // 1_000_000


class Refused(Exception):
    """A check failed; `data` is the refusal in the one shape."""

    def __init__(self, check: Check, data: dict[str, Any]) -> None:
        super().__init__(data["reason"])
        self.check: Check = check
        self.data = data


class Executor:
    """Runs requests from all three routes; journals each as a command, then outcomes."""

    def __init__(
        self,
        journal: Journal,
        drivers: DriverHost,
        authority: AuthorityClient,
        clock: Clock,
        monotonic: Clock = monotonic_ms,
        facts: Callable[[str], Fact | None] = lambda _: None,
    ) -> None:
        """`facts` gives the current fact a device ref produces, with its age applied."""
        self.journal = journal
        self.drivers = drivers
        self.authority = authority
        self.clock = clock
        self.monotonic = monotonic
        self.facts = facts
        self._sent = False
        self._startup_rev = 0 if journal.quarantined else journal.head()
        self.reconcile = False
        """Set when a receipt could not be persisted after its write left: the gateway's next
        tick runs `recover` until the receipt is journalled (DC-26)."""
        # Capture interrupted work *before* startup readback can close the last open hold.
        # Each executor keeps its own generation even if a caller reuses an AuthorityClient.
        self.generation, self.recovering = authority.start_gateway(
            sorted(drivers.links), sorted(self._open_outputs())
        )
        self.awaiting_supervision: set[str] = set()

    def journal_refusal(self, cmd: str) -> dict[str, Any] | None:
        """Verify before effect admission. Never attach a receipt to untrusted history."""
        if not self.journal.check():
            field = "journal_integrity"
        elif self.journal.retained_only:
            field = "journal_retention"
        else:
            return None
        return {
            "cmd": cmd,
            "refused": refusal("fault", "after_owner", field=field),
            "receipt": "rcpt:none",
            "journal_rev": 0,
        }

    def request(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        rule: Rule | None = None,
        routine: Mapping[str, object] | None = None,
        *,
        deadline_ms: int | None = None,
    ) -> dict[str, Any]:
        """Run one `nm_request`; a refusal is a value, never an exception.

        `deadline_ms`, on the monotonic clock, is when the request arrived at the MCP server
        plus its `expires_ms`; a rule or routine's own request starts its clock here.
        """
        if params.get("action") == "stop" and not errors(params, "tools/nm_request.json"):
            return self._stop(principal, grant, params)
        self._sent = False
        cmd = str(params.get("cmd", "none"))
        if blocked := self.journal_refusal(cmd):
            return blocked
        try:
            return self._request(principal, grant, params, rule, routine, deadline_ms)
        except sqlite3.Error:
            if self._sent:
                # The write or renewal has left and may have acted, so this is never a refusal:
                # the command stays journalled as dispatching until a read by cmd (DC-26), which
                # the gateway's next tick makes once storage takes the receipt again.
                self.reconcile = True
                return {"cmd": cmd, "state": "unknown", "receipt": "rcpt:none", "journal_rev": 0}
            # Before anything left: a gateway that cannot persist a reservation refuses new work.
            data = refusal("fault", "later", field="journal", retry_after_ms=1000)
            return {"cmd": cmd, "refused": data, "receipt": "rcpt:none", "journal_rev": 0}

    def _request(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        rule: Rule | None,
        routine: Mapping[str, object] | None,
        deadline_ms: int | None,
    ) -> dict[str, Any]:
        received_ms = self.monotonic()
        cmd = str(params.get("cmd", "none"))
        if errors(params, "tools/nm_request.json"):
            data = refusal("denied", "never", field="params")
            return self._receipt(principal, grant, params, rule, ["limits"], data, None)
        if params["action"] == "renew":
            return self._renew(principal, grant, str(params["cmd"]))
        if params["action"] == "run_routine":
            data = refusal("unsupported", "never", field="action")
            return self._receipt(principal, grant, params, rule, ["limits"], data, None)
        dry = params["action"] == "dry_run"
        passed: list[Check] = []
        try:
            link, action, effect = self._first(grant, params, passed)
            if self.journal.last("routine_run", cmd) is not None:
                raise Refused("command_identity", refusal("command_conflict", "never", field="cmd"))
            prior = self.journal.last("command", cmd)
            if prior is not None and (
                prior.body["target"] != params["target"]
                or prior.body["canonical"] != canonical_args(params["args"])
                or (
                    routine is not None
                    and (prior.body.get("routine"), prior.body.get("routine_step"))
                    != (routine["run"], routine["step"])
                )
            ):
                raise Refused("command_identity", refusal("command_conflict", "never", field="cmd"))
            if prior is not None and not dry:
                return self._repeat(prior, params)
            passed.append("command_identity")
            self._rest(cast(Grant, grant), params, rule, link, action, effect, passed, routine)
            if not dry and not self._towards_safe(link, action, params["args"]):
                self._fence(action)
                self._check_recovery(principal, params["target"], action)
            passed.append("preconditions")
            if dry:
                return self._dry_run(principal, grant, params, link, passed)
            deadline = received_ms + params["expires_ms"] if deadline_ms is None else deadline_ms
            if self.monotonic() >= deadline:
                raise Refused("liveness", _expired())
            passed.append("reservation")
            receipt_params = (
                dict(params) | {"_routine_approval": routine["approval"]} if routine else params
            )
            return self._dispatch(
                principal, cast(Grant, grant), receipt_params, rule, link, action, routine, deadline
            )
        except Refused as refused:
            checks: list[Check] = [*passed, refused.check]
            data = refused.data | {"dry": True} if dry else refused.data
            receipt_params = (
                dict(params) | {"_routine_approval": routine["approval"]} if routine else params
            )
            return self._receipt(
                principal, grant, receipt_params, rule, checks, data, None, dry_run=dry
            )

    def routine_target_refusal(
        self, grant: Grant, targets: set[str], *, check_latch: bool = True
    ) -> dict[str, Any] | None:
        """Check current target permission. A duplicate can be read through a stop latch."""
        try:
            for target in sorted(targets):
                _, action, effect = self._first(
                    grant, {"target": target}, [], check_latch=check_latch
                )
                site = action["nm:site"]
                if site["budget_key"] != effect["budget_key"] or CLASSES.index(
                    site["class"]
                ) > CLASSES.index(effect["class_max"]):
                    return refusal("denied", "after_owner", field="target")
                if action["nm:type"] in HOLD_TYPES and not effect["holds"]:
                    return refusal("denied", "after_owner", field="holds")
        except Refused as refused:
            return refused.data
        return None

    def routine_outcome(
        self,
        principal: str,
        grant: Grant | None,
        cmd: str,
        ident: str,
        state: str,
        approval: str | None = None,
        *,
        refused: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record the parent command's state while its individual writes keep their own receipts."""
        params = {"cmd": cmd, "target": ident}
        if approval:
            params["_routine_approval"] = approval
        outcome = {"state": state} if state == "unknown" else {"state": state, "basis": "reported"}
        return self._receipt(principal, grant, params, None, ["approval"], refused, outcome)

    def command(self, cmd: str) -> dict[str, Any] | None:
        """The current outcome of one `cmd`, for any principal that may read it."""
        if self.journal.quarantined:
            return None
        started = self.journal.last("command", cmd)
        view = self._command_view(cmd, started)
        if started is not None and view is not None and view.get("state") in OPEN_COMMANDS:
            thing = str(started.body["target"]).rpartition("/")[0]
            link = self.drivers.links.get(thing)
            if started.rev <= self._startup_rev or _different_serial_boot(
                link, started.body.get("boot")
            ):
                # A stop can confirm a new boot before the tick journals the readback.
                # Project unknown here as for a startup whose recovery could not be persisted.
                return {k: view[k] for k in ("cmd", "receipt", "journal_rev")} | {
                    "state": "unknown"
                }
        return view

    def _dispatch_receipt(self, started: Entry) -> Entry | None:
        """Find the receipt carrying the original dispatch's reservation."""
        body = started.body
        reserved = body["reservation"]
        for receipt in self.journal.entries(started.rev, kinds=("receipt",), key=started.key):
            attached = receipt.body.get("reservation")
            if (
                attached is not None
                and attached["budget_key"] == reserved["budget_key"]
                and attached["amount"] == reserved["amount"]
                and all(receipt.body.get(k) == body[k] for k in ("principal", "target", "args"))
            ):
                return receipt
        return None

    def _recorded_outcome(self, started: Entry) -> Entry | None:
        """Only a validated settlement linked to this dispatch can update its outcome."""
        latest = self.journal.last("outcome", str(started.key))
        if (
            latest is not None
            and latest.rev > started.rev
            and latest.body.get("dispatch_rev") == started.rev
        ):
            return latest
        return None

    def _command_view(self, cmd: str, started: Entry | None) -> dict[str, Any] | None:
        run = self.journal.last("routine_run", cmd)
        if started is None and run is not None:
            outcomes = [
                r
                for r in self.journal.entries(run.rev, kinds=("receipt",), key=cmd)
                if r.body.get("origin") == "routine" and "outcome" in r.body
            ]
            receipt = outcomes[-1] if outcomes else None
        elif started is None:
            receipt = self.journal.last("receipt", cmd)
        else:
            receipt = self._dispatch_receipt(started)
        later = self._recorded_outcome(started) if started is not None else None
        if receipt is None and started is not None:  # dispatching: unknown until read by cmd
            if later is not None:  # unless its node has said since
                settled: dict[str, Any] = later.body["outcome"]
                view = {"cmd": cmd, "receipt": "rcpt:none", "journal_rev": later.rev}
                return view | {k: settled[k] for k in ("state", "basis") if k in settled}
            view = {
                "cmd": cmd,
                "state": "unknown",
                "receipt": "rcpt:none",
                "journal_rev": started.rev,
            }
            return self._with_owner_outcome(str(started.body["target"]), cmd, view)
        if receipt is None:
            return self._dry_view(cmd)
        view: dict[str, Any] = {"cmd": cmd, "receipt": f"rcpt:{receipt.rev:04d}"}
        if "refused" in receipt.body:
            return view | {"refused": receipt.body["refused"], "journal_rev": receipt.rev}
        latest = later if later is not None and later.rev > receipt.rev else receipt
        outcome: dict[str, Any] = latest.body["outcome"]
        view |= {"state": outcome["state"], "journal_rev": latest.rev}
        view |= {k: outcome[k] for k in ("basis", "latched") if k in outcome}
        if "left" in latest.body:
            view["left"] = latest.body["left"]
        lease = self.journal.last("lease_end", cmd)
        if lease is not None and view["state"] == "running":
            view["until_ms"] = lease.body["until_ms"]
        if view["state"] == "unknown" and started is not None:
            return self._with_owner_outcome(str(started.body["target"]), cmd, view)
        return view

    def _with_owner_outcome(self, target: str, cmd: str, view: dict[str, Any]) -> dict[str, Any]:
        owner = self._owner_reconciliation(target, cmd)
        if owner.get("settled") is True:
            return view | {"state": owner["outcome"]["state"], "basis": "native"}
        return view

    def _owner_reconciliation(self, target: str, cmd: str) -> dict[str, Any]:
        thing, _, ref = target.rpartition("/")
        link = self.drivers.links.get(thing)
        if (
            link is None
            or not isinstance(link.session, AdapterSession)
            or link.description.get("actions", {}).get(ref, {}).get("nm:type") != "run"
        ):
            return {}
        return self.authority.reconciliation(target, cmd)

    def _dry_view(self, cmd: str) -> dict[str, Any] | None:
        """A `cmd` used only for dry runs: the latest one's receipt, marked `dry`; none acted."""
        dry = self.journal.last("dry_run", cmd)
        if dry is None:
            return None
        view: dict[str, Any] = {"cmd": cmd, "receipt": f"rcpt:{dry.rev:04d}"}
        view["journal_rev"] = dry.rev
        if "refused" in dry.body:
            return view | {"refused": dict(dry.body["refused"]) | {"dry": True}}
        return view | {"dry": True}

    def prepare_recovery(self) -> None:
        """Recheck open dispatches before serving. The tick reconstructs missing receipts."""
        try:
            for started in self.journal.entries(kinds=("command",)):
                previous = self._command_view(str(started.key), started)
                if previous is not None and previous.get("state") in OPEN_COMMANDS:
                    self._settle_command(started, previous, fresh_session=True)
        except sqlite3.Error:
            self.reconcile = True
            return
        self._startup_rev = 0

    def _open_outputs(self) -> set[str]:
        """Physical budgets still in use or unaccounted for, across all routes and aliases."""
        if self.journal.quarantined or self.journal.retained_only:
            return {
                action["nm:site"]["budget_key"]
                for link in self.drivers.links.values()
                for action in link.description.get("actions", {}).values()
                if action["nm:type"] in HOLD_TYPES
            }
        keys: set[str] = set()
        for started in self.journal.entries(kinds=("command",)):
            view = self._command_view(str(started.key), started)
            if view is None or view.get("state") in OPEN_COMMANDS:
                # Even a zero-cost request to switch off can have an unknown outcome.
                keys.add(started.body["reservation"]["budget_key"])
        return keys

    def _idle(self, key: str) -> bool:
        """Require fresh health for the installed output, including every local alias."""
        found = False
        for thing, link in self.drivers.links.items():
            actions = {
                ref: action
                for ref, action in link.description["actions"].items()
                if action["nm:site"]["budget_key"] == key
            }
            if not actions:
                continue
            found = True
            if (
                not isinstance(link.session, SerialSession)
                or link.session.thing != thing
                or link.session.keys is None
                or link.lost
            ):
                return False
            health = self.drivers.health(thing)
            if (
                not isinstance(health, Result)
                or errors(health.result, "methods.schema.json", "health.result")
                or health.result["boot"] != link.session.boot
                or health.result["fw"] != link.description["nm:site"]["fw"]
                or any(
                    action["nm:stop"] in cast(list[str], health.result["latched"])
                    for action in actions.values()
                )
                or any(
                    lease["ref"] in actions
                    for lease in cast(list[dict[str, Any]], health.result["leases"])
                )
            ):
                return False
        return found

    def finish_recovery(self) -> None:
        """Only a tick after readback can open the post-restart supervision window."""
        if self.reconcile or not self.recovering:
            return
        for key in sorted(self.recovering - self._open_outputs()):
            if not self._idle(key):
                continue
            try:
                self._fence_renewals(key, None)
            except Refused:
                continue
            if self.authority.recovered(self.generation, key):
                self.recovering.remove(key)
                self.awaiting_supervision.add(key)

    def _check_recovery(self, principal: str, target: str, action: Mapping[str, Any]) -> None:
        """No reservation or challenge until this hold has fresh supervision (H1-X2)."""
        key = action["nm:site"]["budget_key"]
        if key in self.recovering:
            raise Refused(
                "preconditions",
                refusal("prereq", "later", field="gateway_recovery", retry_after_ms=1000),
            )
        if key in self.awaiting_supervision:
            try:
                confirmed = self.authority.supervised(self.generation, principal, target)
            except OSError as error:
                raise Refused("authority", _unsent()) from error
            if not confirmed:
                raise Refused(
                    "preconditions", refusal("prereq", "after_owner", field="restart_supervision")
                )

    def recover(self, grants: Mapping[str, Grant]) -> None:
        """Recheck open commands after a restart and reconstruct any missing receipts (DC-26)."""
        self.reconcile = True
        try:
            self._recover(grants)
        except sqlite3.Error:
            return  # storage still refuses: the next tick tries again
        self._startup_rev = 0
        self.reconcile = False

    def _recover(self, grants: Mapping[str, Grant]) -> None:
        for started in self.journal.entries(kinds=("command",)):
            cmd = str(started.key)
            if self._dispatch_receipt(started) is not None:
                previous = self._command_view(cmd, started)
                if previous is not None and previous.get("state") in OPEN_COMMANDS:
                    self._settle_command(started, previous, fresh_session=True)
                continue
            body = started.body
            thing = str(body["target"]).rpartition("/")[0]
            # Validated terminal evidence already linked to this dispatch settles it.
            latest = self._recorded_outcome(started)
            recorded = latest.body["outcome"] if latest is not None else None
            outcome = (
                recorded
                if recorded is not None and recorded["state"] not in OPEN_COMMANDS
                else self._settle_command(started)
            )
            reservation = dict(body["reservation"])
            if outcome["state"] != "unknown":
                reservation["state"] = "spent"
                self._refresh(thing)
            params = {"cmd": cmd, "target": body["target"], "args": body["args"]}
            grant = grants.get(str(body["principal"]))
            self._receipt(
                str(body["principal"]), grant, params, None, ORDER, None, outcome, reservation
            )

    def settle_command_boot(self, cmd: str) -> None:
        """Reconcile a command against a boot already confirmed by the link."""
        started = self.journal.last("command", cmd)
        if started is None:
            return
        thing = str(started.body["target"]).rpartition("/")[0]
        if _different_serial_boot(self.drivers.links.get(thing), started.body.get("boot")):
            view = self._command_view(cmd, started)
            if view is not None and view.get("state") in OPEN_COMMANDS:
                self._settle_command(started, view, fresh_session=True)

    def settle_commands(self, reconnected: Set[str]) -> None:
        """Read running holds and commands whose outcome may have changed on a lost link.

        A missing lease or a newer boot in `health` is evidence beside the outcome.
        """
        for started in self.journal.entries(kinds=("command",)):
            cmd = str(started.key)
            view = self._command_view(cmd, started)
            if view is None or view.get("state") not in OPEN_COMMANDS:
                continue
            thing, _, ref = str(started.body["target"]).rpartition("/")
            link = self.drivers.links.get(thing)
            action: dict[str, Any] = link.description["actions"].get(ref, {}) if link else {}
            if thing in reconnected or (
                view["state"] == "running" and action.get("nm:type") in HOLD_TYPES
            ):
                self._settle_command(started, view, fresh_session=thing in reconnected)

    def _settle_command(
        self,
        started: Entry,
        previous: Mapping[str, Any] | None = None,
        *,
        fresh_session: bool = False,
    ) -> dict[str, Any]:
        """Settle a dispatch with a validated command read on its own device.

        For a previously recorded command, journal changes to the outcome. Retain native
        evidence in the journal without exporting device-side identifiers to the caller.
        """
        cmd = str(started.key)
        thing, _, ref = str(started.body["target"]).rpartition("/")
        link = self.drivers.links.get(thing)
        boot = started.body.get("boot")
        try:
            reply = (
                self.drivers.call(thing, "read", {"cmd": cmd})
                if link is not None and not _different_serial_boot(link, boot)
                else None
            )
        except OSError:
            reply = None
        different_boot = _different_serial_boot(link, boot)
        outcome: dict[str, Any] = {"state": "unknown"}
        evidence: dict[str, Any] = {}
        if (
            not different_boot
            and isinstance(reply, Result)
            and reply.result.get("cmd") == cmd
            and not errors(reply.result, "methods.schema.json", "command")
            and reply.result["state"] != "unknown"
        ):
            outcome = {name: reply.result[name] for name in ("state", "basis")}
            evidence = {
                name: reply.result[name] for name in ("native", "result") if name in reply.result
            }
        changed = previous is not None and any(
            outcome.get(name) != previous.get(name) for name in ("state", "basis")
        )
        if changed or evidence or (fresh_session and different_boot):
            body: dict[str, Any] = {
                "cmd": cmd,
                "thing": thing,
                "dispatch_rev": started.rev,
                "outcome": outcome,
                **evidence,
            }
            action: dict[str, Any] = link.description["actions"].get(ref, {}) if link else {}
            if (changed or different_boot) and action.get("nm:type") in HOLD_TYPES:
                health = self.drivers.health(thing)
                if isinstance(health, Result) and not errors(
                    health.result, "methods.schema.json", "health.result"
                ):
                    health_boot = health.result["boot"]
                    if health_boot != boot:
                        body["health"] = {"boot": health_boot, "why": "new_boot"}
                    elif _lease(health, ref, cmd) is None:
                        body["health"] = {"boot": health_boot, "why": "no_lease"}
            if changed or evidence or "health" in body:
                self.journal.append("outcome", body, key=cmd)
        return outcome

    def event(self, thing: str, params: Mapping[str, Any]) -> None:
        """Journal a node's `command` or `lease` event against the command it names.

        Only the thing the command was sent to, in the same boot, can move it, and
        only along a valid transition: another device's `cmd`, or one from before a reboot, is
        not this command (DC-11), and a final state never changes.
        """
        if params.get("kind") not in ("command", "lease") or errors(
            params, "methods.schema.json", "event.params"
        ):
            return
        cmd = str(params["cmd"])
        started = self.journal.last("command", cmd)
        link = self.drivers.links.get(thing)
        if (
            started is None
            or link is None
            or str(started.body["target"]).rpartition("/")[0] != thing
            or started.body.get("boot") != link.session.boot
        ):
            return
        view = self._command_view(cmd, started)
        current = None if view is None or "refused" in view else view["state"]
        if params.get("state") not in EVENT_MOVES.get(str(current), ()):
            return
        if current == "unknown":  # settled at last: the revision the agent reads must be current
            self._refresh(thing)
        body: dict[str, Any] = {
            "cmd": cmd,
            "thing": thing,
            "dispatch_rev": started.rev,
            "outcome": {"state": params["state"], "basis": params["basis"]},
        }
        body.update({k: params[k] for k in ("left", "native", "rb", "result") if k in params})
        self.journal.append("outcome", body, key=cmd)

    def _first(
        self,
        grant: Grant | None,
        params: Mapping[str, Any],
        passed: list[Check],
        *,
        check_latch: bool = True,
    ) -> tuple[Link, dict[str, Any], dict[str, Any]]:
        """Checks 1 to 3: the stop latch, the principal and the grant."""
        target: str = params["target"]
        thing, _, ref = target.rpartition("/")
        link = self.drivers.links.get(thing)
        action: dict[str, Any] = link.description["actions"].get(ref, {}) if link else {}
        if check_latch and link and action and action["nm:stop"] in link.latched:
            raise Refused("stop_latch", refusal("stop_latched", "after_local_reset", field="scope"))
        passed.append("stop_latch")
        if grant is None:
            raise Refused("principal", refusal("denied", "after_owner", field="principal"))
        passed.append("principal")
        effect = next((e for e in grant["effects"] if e["target"] == target), None)
        if "act" not in grant["scopes"] or effect is None or link is None or not action:
            raise Refused("grant", refusal("denied", "after_owner", field="target"))
        if "revoked" in grant or parse_iso(grant["expires"]) <= self.clock():
            raise Refused("grant", refusal("denied", "after_owner", field="grant"))
        passed.append("grant")
        return link, action, cast(dict[str, Any], effect)

    def _rest(
        self,
        grant: Grant,
        params: Mapping[str, Any],
        rule: Rule | None,
        link: Link,
        action: dict[str, Any],
        effect: dict[str, Any],
        passed: list[Check],
        routine: Mapping[str, object] | None,
    ) -> None:
        """Checks 5 to 8: request age and liveness, limits, approval, preconditions."""
        if params["action"] == "request":
            if self.authority.simulated and not link.simulated:
                raise Refused("liveness", refusal("denied", "after_owner", field="authority"))
            if params["expect_boot"] != link.session.boot:
                fields = {"value": params["expect_boot"], "bound": link.session.boot}
                raise Refused(
                    "liveness", refusal("stale_revision", "never", field="expect_boot", **fields)
                )
            if params["expect_rev"] != link.rev:
                fields = {"value": params["expect_rev"], "bound": link.rev}
                raise Refused(
                    "liveness", refusal("stale_revision", "never", field="expect_rev", **fields)
                )
            direct = (
                routine is None
                and rule is None
                and grant["liveness"] in ("transport", "host_asserted")
            )
            if direct and self.authority.account == "shared_account":
                # SP-24: an agent's request is signed only by a service under its own account.
                # The rule is the authority's, which refuses the same way (authority.py).
                shared = refusal("denied", "after_owner", "authority", field="authority")
                raise Refused("liveness", shared)
        passed.append("liveness")
        self._limits(
            action,
            effect,
            params["args"],
            params["target"],
            self.clock(),
            hold_cost(action, params["args"], action["nm:limits"]["max_window_ms"]),
        )
        passed.append("limits")
        if rule is not None and not str(rule.get("approval", "")).startswith("approval:"):
            raise Refused("approval", refusal("denied", "after_owner", field="approval"))
        passed.append("approval")
        site = action["nm:site"]
        if isinstance(link.session, AdapterSession) and action["nm:type"] == "run":
            op = params["args"].get("op")
            if op not in site.get("qual", {}):
                raise Refused("preconditions", refusal("unavailable", "after_owner", field="op"))
            return
        for name in site.get("prereq", ()):
            if name not in PREREQS or "tested" not in action["nm:site"]["stop"]:
                raise Refused("preconditions", refusal("prereq", "after_owner", field=name))

    def _limits(
        self,
        action: Mapping[str, Any],
        effect: Mapping[str, Any],
        args: Mapping[str, Any],
        target: str,
        now: int,
        on_ms: int,
        *,
        renewal: bool = False,
    ) -> None:
        """The device's sheet intersected with the grant: names, types, values and totals."""
        try:
            check_args(args)
        except ArgsError:
            raise Refused("limits", refusal("bad_unit", "never", field="args")) from None
        schema: dict[str, Any] = action["input"]
        if action["nm:type"] == "run":
            if (
                next(cast(Any, Draft202012Validator(schema)).iter_errors(dict(args)), None)
                is not None
            ):
                raise Refused("limits", refusal("bad_unit", "never", field="args"))
        else:
            self._argument_limits(schema, args)
        if action["nm:type"] in HOLD_TYPES and not effect["holds"]:
            raise Refused("limits", refusal("denied", "after_owner", field="holds"))
        starts, spent = self.today(target, now)
        if not renewal and starts >= effect["max_starts_per_day"]:
            fields = {"value": starts + 1, "bound": effect["max_starts_per_day"]}
            raise Refused(
                "limits",
                refusal("over_budget", "after_owner", field="max_starts_per_day", **fields),
            )
        for name, bound in effect["max_total"].items():
            if spent + on_ms > bound:
                fields = {"value": spent + on_ms, "bound": bound, "unit": "ms"}
                raise Refused("limits", refusal("over_budget", "after_owner", field=name, **fields))

    def _argument_limits(self, schema: Mapping[str, Any], args: Mapping[str, Any]) -> None:
        declared: dict[str, Any] = schema.get("properties", {})
        for name in set(args) ^ set(declared):
            if name in args or name in schema.get("required", ()):
                raise Refused("limits", refusal("bad_unit", "never", field=name))
        for name, value in args.items():
            spec = declared[name]
            unit = {"unit": spec["unit"]} if "unit" in spec else {}
            expected_type = {"boolean": bool, "integer": int, "string": str}.get(spec.get("type"))
            if expected_type is not None and type(value) is not expected_type:
                raise Refused("limits", refusal("bad_unit", "never", field=name))
            if "enum" in spec and value not in spec["enum"]:
                raise Refused(
                    "limits",
                    refusal("out_of_range", "never", field=name, value=value, bound=spec["enum"]),
                )
            if "maximum" in spec and value > spec["maximum"]:
                raise Refused(
                    "limits",
                    refusal(
                        "out_of_range",
                        "never",
                        field=name,
                        value=value,
                        bound=spec["maximum"],
                        **unit,
                    ),
                )
            if "minimum" in spec and value < spec["minimum"]:
                raise Refused(
                    "limits",
                    refusal(
                        "out_of_range",
                        "never",
                        field=name,
                        value=value,
                        bound=spec["minimum"],
                        **unit,
                    ),
                )

    def today(self, target: str, now: int) -> tuple[int, int]:
        """This gateway's tally for an output over the last day: starts and on-time."""
        released = {e.key for e in self.journal.entries(kinds=("release",))}
        starts = on_ms = 0
        for entry in self.journal.entries(kinds=("command",)):
            if (
                entry.at >= now - DAY_MS
                and entry.body["target"] == target
                and entry.key not in released
            ):
                starts += 1
                on_ms += int(entry.body["reservation"]["amount"].get("on_ms", 0))
        settled = {
            e.body["attempt"]: e.body["on_ms"]
            for e in self.journal.entries(kinds=("renewal_result",))
        }
        for entry in self.journal.entries(kinds=("renewal",)):
            if entry.at >= now - DAY_MS and entry.body["target"] == target:
                on_ms += int(settled.get(entry.rev, entry.body["on_ms"]))
        return starts, on_ms

    def _dry_run(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        link: Link,
        passed: list[Check],
    ) -> dict[str, Any]:
        """Ask the device to run its checks up to step 11, with nothing reserved; its receipt is
        journalled as a dry run. A lost reply is a `fault` refusal, never `unknown`: none acts."""
        ref = params["target"].rpartition("/")[2]
        dry = {
            "ref": ref,
            "args": params["args"],
            "cmd": params["cmd"],
            "rev": link.rev,
            "dry": True,
        }
        reply = self.drivers.call(link.description["id"], "write", dry)
        if isinstance(reply, Error) and reply.refusal is not None:
            return self._receipt(
                principal,
                grant,
                params,
                None,
                [*passed, "device"],
                dict(reply.refusal.data),
                None,
                dry_run=True,
            )
        if not isinstance(reply, Result):
            data = refusal("fault", "later", field="reply", retry_after_ms=1000, dry=True)
            return self._receipt(
                principal, grant, params, None, [*passed, "device"], data, None, dry_run=True
            )
        return self._receipt(
            principal, grant, params, None, [*passed, "device"], None, None, dry_run=True
        )

    def _repeat(self, prior: Entry, params: Mapping[str, Any]) -> dict[str, Any]:
        """SP-34: the same `cmd`, target and arguments get the first outcome and start nothing."""
        cmd = str(params["cmd"])
        entry = self.journal.append("retry", {"cmd": cmd}, key=cmd)
        view = self.command(cmd) or {"cmd": cmd, "state": "unknown", "receipt": "rcpt:none"}
        return view | {"journal_rev": entry.rev, "dup": True}

    def _dispatch(
        self,
        principal: str,
        grant: Grant,
        params: Mapping[str, Any],
        rule: Rule | None,
        link: Link,
        action: Mapping[str, Any],
        routine: Mapping[str, object] | None,
        deadline: int,
    ) -> dict[str, Any]:
        """Checks 9 to 11: reserve and journal the command, then the authority, then the device.

        The request's deadline is checked again immediately before either transport sends: by
        this executor before the serial write, and by the authority before the adapter send.
        """
        cmd, target, args = str(params["cmd"]), str(params["target"]), params["args"]
        thing, ref = link.description["id"], target.rpartition("/")[2]
        checks: list[Check] = list(ORDER[:9])
        reservation = {
            "budget_key": action["nm:site"]["budget_key"],
            "amount": {"on_ms": hold_cost(action, args, action["nm:limits"]["max_window_ms"])},
            "state": "held",
        }
        try:
            started = self.journal.append(
                "command",
                {
                    "cmd": cmd,
                    "target": target,
                    "args": args,
                    "canonical": canonical_args(args),
                    "principal": principal,
                    "state": "dispatching",
                    "reservation": reservation,
                    "boot": link.session.boot,
                    **(
                        {"routine": routine["run"], "routine_step": routine["step"]}
                        if routine
                        else {}
                    ),
                },
                key=cmd,
            )
        except sqlite3.Error:
            data = refusal("fault", "later", field="reservation", retry_after_ms=1000)
            return {
                "cmd": cmd,
                "refused": data,
                "receipt": "rcpt:none",
                "journal_rev": self.journal.head(),
            }
        request = {
            "principal": principal,
            "generation": self.generation,
            "cmd": cmd,
            "target": target,
            "args": args,
            "origin": "rule" if rule else "direct",
            "expect_boot": params["expect_boot"],
            "expect_rev": params["expect_rev"],
            "rule": rule,
            **(routine or {}),
        }
        via_adapter = isinstance(link.session, AdapterSession)
        if via_adapter and self.monotonic() >= deadline:
            return self._released(
                principal, grant, params, rule, [*checks, "liveness"], _expired(), reservation
            )
        if via_adapter:
            self._sent = True
            try:  # the authority checks the same deadline again just before its adapter send
                checked = self.authority.adapter_execute(request | {"deadline_ms": deadline})
            except NotSent:  # interrupted before the request left: nothing can have acted
                self._sent = False
                checked = {"refused": _unsent()}
            except OSError:
                checked = {}
            reply = adapter_reply(checked.get("reply"))
        else:
            checked, reply = self._send_write(thing, ref, request, deadline)
            if "adm" in checked:
                self.awaiting_supervision.discard(action["nm:site"]["budget_key"])
        checks.append("authority")
        if checked.get("expired"):  # signed, then past the deadline: the write never left
            return self._released(
                principal, grant, params, rule, [*checks, "liveness"], _expired(), reservation
            )
        if "refused" in checked:
            return self._released(
                principal,
                grant,
                params,
                rule,
                [*checks, "device"] if checked.get("device_refusal") else checks,
                checked["refused"],
                reservation,
            )
        device = {"thing": thing, "boot": link.session.boot, "rev": link.rev}
        refused = _device_refusal(reply)
        if refused is not None and not via_adapter and self._settle(cmd, refused):
            return self._released(
                principal, grant, params, rule, [*checks, "device"], refused, reservation, device
            )
        if (
            isinstance(reply, Result)
            and reply.result.get("cmd") == cmd
            and "state" in reply.result  # write.result also admits a dry-run reply
            and (via_adapter or started.body["boot"] == link.session.boot)
            and not errors(reply.result, "methods.schema.json", "write.result")
        ):
            if not via_adapter:
                self._settle(cmd, None)
            else:
                device["rev"] = link.rev = cast(int, reply.result["rev"])
            # The wire schema permits an omitted basis only for accepted or running writes.
            outcome = {
                "state": reply.result["state"],
                "basis": reply.result.get("basis", "reported"),
            }
            evidence = {k: reply.result[k] for k in ("native", "rb") if k in reply.result}
            if evidence:
                self.journal.append(
                    "outcome",
                    {
                        "cmd": cmd,
                        "thing": thing,
                        "dispatch_rev": started.rev,
                        "outcome": outcome,
                        **evidence,
                    },
                    key=cmd,
                )
            spent = reservation | {"state": "spent"}
            return self._receipt(
                principal,
                grant,
                params,
                rule,
                [*checks, "device"],
                None,
                outcome,
                spent,
                device,
                left=reply.result.get("left"),
                lease_end=reply.result.get("lease_end"),
            )
        # An invalid or lost reply, or an unproven refusal: read by cmd and never resend.
        outcome = self._settle_command(started)
        held = reservation if outcome["state"] == "unknown" else reservation | {"state": "spent"}
        self._refresh(thing)  # the write may have committed and moved the revision
        device["rev"] = link.rev
        return self._receipt(
            principal, grant, params, rule, [*checks, "device"], None, outcome, held, device
        )

    def _refresh(self, thing: str) -> None:
        """Read `health` again, so the thing's revision is current after an uncertain write."""
        if thing in self.drivers.links:
            self.drivers.health(thing)

    def _towards_safe(self, link: Link, action: Mapping[str, Any], args: Mapping[str, Any]) -> bool:
        """DC-26 and SP-19: an instrument operation qualified here, whose installed direction is
        towards safe in the current state read from fresh measured facts, is never fenced."""
        site = action["nm:site"]
        op = args.get("op")
        if action["nm:type"] != "run" or op not in site.get("qual", {}):
            return False
        direction = site.get("direction", {}).get(op, "unknown")
        if not isinstance(direction, Mapping):
            return direction == "towards"
        thing = link.description["id"]
        for condition in cast(list[dict[str, Any]], direction["towards_if"]):
            fact = self.facts(f"{thing}/{condition['ref']}")
            if fact is None or (fact["kind"], fact["state"]) != ("measured", "fresh"):
                return False
            value, bound = fact["value"], condition["value"]
            numbers = all(type(v) in (int, float) for v in (value, bound))
            if not (numbers or type(value) is type(bound)):
                return False
            if not COMPARE[condition["op"]](value, bound):
                return False
        return True

    def _fence(self, action: Mapping[str, Any], renewing: str | None = None) -> None:
        """DC-26: settle every unresolved command and renewal for this physical output before
        another write or admission for it; one the node cannot answer for fences the output.
        Never a stop."""
        key = action["nm:site"]["budget_key"]
        self._fence_renewals(key, renewing)
        for entry in self.journal.entries(kinds=("command",)):
            cmd = str(entry.key)
            if entry.body["reservation"]["budget_key"] != key:
                continue
            target = str(entry.body["target"])
            thing = target.rpartition("/")[0]
            owner = self._owner_reconciliation(target, cmd)
            if owner.get("release_required") is True and owner.get("released") is not True:
                raise Refused("preconditions", refusal("fenced", "after_reconcile", field="target"))
            if owner.get("released") is True:
                latest = self._recorded_outcome(entry)
                if owner.get("settled") is True and (
                    latest is None or latest.body["outcome"] != owner["outcome"]
                ):
                    self.journal.append(
                        "outcome",
                        {
                            "cmd": cmd,
                            "thing": thing,
                            "dispatch_rev": entry.rev,
                            "outcome": owner["outcome"],
                        },
                        key=cmd,
                    )
                continue
            previous = self._command_view(cmd, entry)
            if previous is not None and previous.get("state") not in OPEN_COMMANDS:
                continue
            settled = self._settle_command(entry, previous)
            if settled["state"] == "unknown":
                raise Refused("preconditions", refusal("fenced", "after_reconcile", field="target"))
            if previous is None or previous.get("state") == "unknown":
                self._refresh(thing)

    def _fence_renewals(self, key: str, renewing: str | None) -> None:
        """A renewal whose reply and health read were both lost is settled by its lease end: the
        lease at the renewal's end shows it took, and no lease (or a new boot) shows the lease
        is over. A lease still at another end leaves it unresolved, so the output is fenced."""
        resolved = {e.body["attempt"] for e in self.journal.entries(kinds=("renewal_result",))}
        for attempt in self.journal.entries(kinds=("renewal",)):
            cmd = str(attempt.key)
            started = self.journal.last("command", cmd)
            if (
                attempt.rev in resolved
                or cmd == renewing  # the renewal of this cmd settles its own attempt first
                or started is None
                or started.body["reservation"]["budget_key"] != key
            ):
                continue
            thing, _, ref = str(attempt.body["target"]).rpartition("/")
            health = self.drivers.health(thing) if thing in self.drivers.links else None
            if not isinstance(health, Result):
                raise Refused("preconditions", refusal("fenced", "after_reconcile", field="target"))
            same_boot = health.result["boot"] == attempt.body["boot"]
            lease = _lease(health, ref, cmd) if same_boot else None
            if lease is not None and lease["lease_end"] != attempt.body["end"]:
                raise Refused(
                    "preconditions", refusal("fenced", "after_reconcile", field="lease_end")
                )
            body: dict[str, Any] = {"on_ms": attempt.body["on_ms"], "attempt": attempt.rev}
            if lease is not None:
                body["lease_end"] = lease["lease_end"]
            self.journal.append("renewal_result", body, key=cmd)  # it may have run: still spent

    def _send_write(
        self,
        thing: str,
        ref: str,
        request: Mapping[str, Any],
        deadline: int,
    ) -> tuple[dict[str, Any], Reply]:
        cmd = request["cmd"]
        sent = False
        try:
            begun = self.authority.begin(request)
            if "refused" in begun:
                return begun, None
            challenge = self.drivers.call(thing, "challenge", begun["challenge"])
            if not isinstance(challenge, Result):
                return {
                    "device_refusal": True,
                    "refused": _device_refusal(challenge)
                    or refusal(
                        "fault",
                        "later",
                        field="challenge",
                        retry_after_ms=1000,
                    ),
                }, None
            signed = self.authority.sign(cmd, challenge.result)
            if "refused" in signed:
                return signed, None
            if self.monotonic() >= deadline:
                return {"expired": True}, None
            self._sent = sent = True
            reply = self.drivers.call(
                thing,
                "write",
                {
                    "ref": ref,
                    "args": request["args"],
                    "cmd": cmd,
                    "rev": signed["rev"],
                    "adm": signed["adm"],
                    "auth": signed["auth"],
                },
            )
            return signed, reply
        except OSError:
            # Only a failure before the write was handed to the link is proven unsent (DC-26).
            return ({}, None) if sent else ({"refused": _unsent()}, None)

    def _settle(self, cmd: str, data: Mapping[str, object] | None) -> bool:
        try:
            return self.authority.settle(cmd, data)
        except OSError:
            return False

    def _renew(self, principal: str, grant: Grant | None, cmd: str) -> dict[str, Any]:
        """Journal one renewal and settle a missing reply from the device's lease table."""
        prior = self.journal.last("command", cmd)
        params: dict[str, Any] = {"cmd": cmd}
        passed: list[Check] = []
        try:
            if prior is None or prior.body["principal"] != principal:
                raise Refused("command_identity", refusal("expired", "never", field="cmd"))
            if "routine" in prior.body:
                raise Refused("command_identity", refusal("denied", "never", field="routine"))
            target = prior.body["target"]
            params |= {"target": target, "args": prior.body["args"]}
            link, action, effect = self._first(grant, params, passed)
            if action["nm:type"] not in HOLD_TYPES:
                raise Refused("limits", refusal("unsupported", "never", field="target"))
            self._fence(action, renewing=cmd)
            self._check_recovery(principal, target, action)
            if self.authority.account == "shared_account" or (
                self.authority.simulated and not link.simulated
            ):
                raise Refused("liveness", refusal("denied", "after_owner", field="authority"))
            thing, _, ref = target.rpartition("/")
            health = self.drivers.health(thing)
            lease = _lease(health, ref, cmd)
            if not isinstance(health, Result):
                raise Refused(
                    "device", refusal("unavailable", "later", field="health", retry_after_ms=1000)
                )
            if lease is None:
                raise Refused("device", refusal("expired", "never", field="cmd"))
            old_end = int(lease["lease_end"])
            device = {"thing": thing, "boot": health.result["boot"], "rev": link.rev}
            prior_attempt = self.journal.last("renewal", cmd)
            last_result = self.journal.last("renewal_result", cmd)
            if prior_attempt is not None and (
                last_result is None or last_result.rev < prior_attempt.rev
            ):
                if (
                    prior_attempt.body["boot"] == health.result["boot"]
                    and old_end == prior_attempt.body["end"]
                ):
                    self.journal.append(
                        "renewal_result",
                        {
                            "on_ms": prior_attempt.body["on_ms"],
                            "attempt": prior_attempt.rev,
                            "lease_end": old_end,
                        },
                        key=cmd,
                    )
                    return self._receipt(
                        principal,
                        grant,
                        params,
                        None,
                        list(ORDER),
                        None,
                        {"state": "running", "basis": "reported"},
                        device=device,
                        lease_end=old_end,
                    )
                raise Refused("device", refusal("fenced", "after_reconcile", field="lease_end"))
            window = action["nm:limits"]["max_window_ms"]
            estimated_end = wrap(cast(int, health.result["tick"]) + window)
            extension = max(0, diff(estimated_end, old_end))
            self._limits(
                action, effect, params["args"], target, self.clock(), extension, renewal=True
            )
            request = {
                "cmd": cmd,
                "target": target,
                "principal": principal,
                "generation": self.generation,
                "args": params["args"],
                "origin": "direct",
                "renew": True,
                "expect_boot": health.result["boot"],
                "expect_rev": link.rev,
            }
            via_adapter = isinstance(link.session, AdapterSession)
            challenge: Result | None = None
            end = estimated_end
            if not via_adapter:
                started = self.authority.begin(request)
                if "refused" in started:
                    raise Refused("authority", started["refused"])
                response = self.drivers.call(thing, "challenge", started["challenge"])
                if not isinstance(response, Result):
                    raise Refused(
                        "device",
                        _device_refusal(response)
                        or refusal(
                            "unavailable",
                            "later",
                            field="challenge",
                            retry_after_ms=1000,
                        ),
                    )
                challenge = response
                end = cast(int, challenge.result["end"])
            if diff(end, old_end) <= 0:
                raise Refused("device", refusal("expired", "new_admission", field="adm.end"))
            attempt = self.journal.append(
                "renewal",
                {
                    "cmd": cmd,
                    "target": target,
                    "on_ms": diff(end, old_end),
                    "boot": health.result["boot"],
                    "end": end,
                },
                key=cmd,
            )
            signed: dict[str, Any] = {}
            reply: Reply = None
            try:
                if challenge is None:
                    self._sent = True
                    relayed = self.authority.adapter_execute(request)
                    signed = relayed.get("signed", relayed)
                    reply = adapter_reply(relayed.get("reply"))
                else:
                    signed = self.authority.sign(cmd, challenge.result)
                    if "adm" in signed:
                        self._sent = True
                        reply = self.drivers.call(
                            thing,
                            "renew",
                            {
                                "cmd": cmd,
                                "ref": ref,
                                "rev": signed["rev"],
                                "adm": signed["adm"],
                                "auth": signed["auth"],
                            },
                        )
            except OSError:
                pass
            if "refused" in signed:
                self.journal.append("renewal_result", {"on_ms": 0, "attempt": attempt.rev}, key=cmd)
                raise Refused("authority", signed["refused"])
            if "adm" in signed:
                end = signed["adm"]["end"]
            evidence = (
                reply.result
                if isinstance(reply, Result)
                else _lease(self.drivers.health(thing), ref, cmd)
            )
            checks: list[Check] = list(ORDER)
            if evidence is not None and evidence.get("lease_end") == end:
                body = {
                    "on_ms": signed.get("on_ms", attempt.body["on_ms"]),
                    "lease_end": end,
                    "attempt": attempt.rev,
                }
                self.journal.append("renewal_result", body, key=cmd)
                if not via_adapter:
                    self._settle(cmd, None)
                return self._receipt(
                    principal,
                    grant,
                    params,
                    None,
                    checks,
                    None,
                    {"state": "running", "basis": "reported"},
                    device=device,
                    left=evidence.get("left"),
                    lease_end=end,
                )
            refused = _device_refusal(reply)
            if refused is not None:
                proven = not via_adapter and self._settle(cmd, refused)
                self.journal.append(
                    "renewal_result",
                    {
                        "on_ms": 0 if proven else signed.get("on_ms", attempt.body["on_ms"]),
                        "attempt": attempt.rev,
                    },
                    key=cmd,
                )
                return self._receipt(
                    principal, grant, params, None, checks, refused, None, device=device
                )
            return self._receipt(
                principal, grant, params, None, checks, None, {"state": "unknown"}, device=device
            )
        except Refused as refused:
            return self._receipt(
                principal, grant, params, None, [*passed, refused.check], refused.data, None
            )

    def _stop(
        self, principal: str, grant: Grant | None, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        """A stop: no admission or budget, and the device before the journal (DC-8, DC-26)."""
        thing, _, domain = str(params["scope"]).rpartition("/")
        cmd = str(params["cmd"])
        link = self.drivers.links.get(thing)
        checks: list[Check] = ["principal", "grant"]
        live = grant and "revoked" not in grant and parse_iso(grant["expires"]) > self.clock()
        held = sorted(grant["scopes"]) if grant and live else []
        if not {"stop", "act"} & set(held):  # the MCP server leaves a stop's scope to this check
            data = refusal(
                "denied", "after_owner", field="scope", value=["act", "stop"], bound=held
            )
            return self._stop_receipt(principal, grant, params, checks, data, None, None)
        if link is None:
            # Permission was checked above. This scope names an uninstalled target.
            data = refusal("unsupported", "never", field="scope", value=params["scope"])
            return self._stop_receipt(
                principal, grant, params, [*checks, "device"], data, None, None
            )
        boot = link.session.boot
        try:
            reply = self.drivers.call(thing, "stop", {"scope": domain, "cmd": cmd})
        except OSError:
            reply = None
            reason = "link_unavailable"
        else:
            if reply is not None:
                reason = "invalid_reply"
            elif _different_serial_boot(link, boot):
                reason = "boot_changed"
            elif link.health == "offline":
                reason = "link_unavailable"
            else:
                reason = "reply_missing"
        outcome: dict[str, Any] = {"state": "unknown", "reason": reason}
        if isinstance(reply, Result):
            evidence = reply.result
            if evidence.get("cmd") == cmd and not errors(
                evidence, "methods.schema.json", "stop.result"
            ):
                outcome = {name: evidence[name] for name in ("state", "basis", "latched")}
            self.drivers.health(thing)
        device = {"thing": thing, "boot": link.session.boot, "rev": link.rev}
        checks.append("device")
        return self._stop_receipt(
            principal, grant, params, checks, _device_refusal(reply), outcome, device
        )

    def _stop_receipt(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        checks: list[Check],
        refused: dict[str, Any] | None,
        outcome: dict[str, Any] | None,
        device: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            return self._receipt(
                principal, grant, params, None, checks, refused, outcome, device=device, stop=True
            )
        except sqlite3.Error:
            cmd = str(params["cmd"])
            answer: dict[str, Any] = {"cmd": cmd, "receipt": "rcpt:none", "journal_rev": 0}
            if refused is not None:
                return answer | {"refused": refused}
            assert outcome is not None
            return answer | {k: v for k, v in outcome.items() if k != "reason"}

    def _released(
        self,
        principal: str,
        grant: Grant,
        params: Mapping[str, Any],
        rule: Rule | None,
        checks: list[Check],
        data: dict[str, Any],
        reservation: dict[str, Any],
        device: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """A refusal after the reservation: release it, since nothing was committed."""
        cmd = str(params["cmd"])
        self.journal.append("release", {"cmd": cmd}, key=cmd)
        released = reservation | {"state": "released"}
        return self._receipt(principal, grant, params, rule, checks, data, None, released, device)

    def _receipt(
        self,
        principal: str,
        grant: Grant | None,
        params: Mapping[str, Any],
        rule: Rule | None,
        checks: Sequence[Check],
        refused: dict[str, Any] | None,
        outcome: dict[str, Any] | None,
        reservation: dict[str, Any] | None = None,
        device: dict[str, Any] | None = None,
        left: object = None,
        dry_run: bool = False,
        lease_end: object = None,
        *,
        stop: bool = False,
    ) -> dict[str, Any]:
        """Journal one receipt (`receipt.schema.json`) and return the tool's result for it."""
        cmd = str(params.get("cmd", "none"))
        named: Mapping[str, Any] = grant if grant is not None else NO_GRANT
        failed = len(checks) - 1 if refused is not None else None  # the last check listed
        body: dict[str, Any] = {
            "principal": principal,
            "grant": named["id"],
            "grant_digest": named["digest"],
            "route": named["route"],
            "liveness": "rule" if rule else named["liveness"],
            "origin": "rule" if rule else "direct",
            "authority": self.authority.account,
            "cmd": cmd,
            "target": str(params.get("target", params.get("scope", "none"))),
            "checks": [
                {"check": c, "result": "fail" if i == failed else "pass"}
                for i, c in enumerate(checks)
            ],
        }
        if stop:
            body["action"] = "stop"
        for name in ("args", "objective", "occurrence"):
            if isinstance(params.get(name), dict | str):
                body[name] = params[name]
        if "_routine_approval" in params:
            body["origin"] = "routine"
            body["approval"] = params["_routine_approval"]
        elif rule is not None:
            body["approval"] = rule.get("approval", "approval:none")
        if device is not None:
            body["device"] = device
        if reservation is not None:
            body["reservation"] = reservation
        if refused is not None:
            body["refused"] = refused
        else:
            body["outcome"] = outcome or {"state": "accepted", "basis": "reported"}
        if reservation is not None and reservation["state"] == "spent":
            body["spent"] = reservation["amount"]
        link = self.drivers.links.get(body["target"].rpartition("/")[0])
        if link is not None and link.simulated:
            body["simulated"] = True
        entry = self.journal.append("dry_run" if dry_run else "receipt", body, key=cmd)
        result: dict[str, Any] = {
            "cmd": cmd,
            "receipt": f"rcpt:{entry.rev:04d}",
            "journal_rev": entry.rev,
        }
        if dry_run:
            return result | ({"refused": refused} if refused else {"dry": True})
        if refused is not None:
            return result | {"refused": refused}
        result |= {k: v for k, v in cast(dict[str, Any], body["outcome"]).items() if k != "reason"}
        if left is not None:
            result["left"] = left
        if type(lease_end) is int and device is not None:
            until = self.drivers.observed_ms(device["thing"], lease_end)
            result["until_ms"] = until
            self.journal.append("lease_end", {"until_ms": until}, key=cmd)
        return result


def _different_serial_boot(link: Link | None, boot: object) -> bool:
    return (
        link is not None and isinstance(link.session, SerialSession) and boot != link.session.boot
    )


def _lease(reply: Reply, ref: str, cmd: str) -> dict[str, Any] | None:
    if not isinstance(reply, Result):
        return None
    leases = cast(list[dict[str, Any]], reply.result["leases"])
    return next((lease for lease in leases if lease["ref"] == ref and lease["cmd"] == cmd), None)


def _expired() -> dict[str, Any]:
    """The request's deadline passed before its write could leave."""
    return refusal("expired", "never", field="expires_ms")


def _unsent() -> dict[str, Any]:
    """The authority could not be reached, or was interrupted, before the write left."""
    return refusal("fault", "later", field="authority", retry_after_ms=1000)


def _device_refusal(reply: Reply) -> dict[str, Any] | None:
    """A node's refusal, passed on unchanged (DC-13)."""
    if isinstance(reply, Error) and reply.refusal is not None:
        return dict(reply.refusal.data)
    return None


def as_receipt(entry: Entry) -> dict[str, Any]:
    """The full receipt an entry of kind `receipt` committed."""
    return {
        "id": f"rcpt:{entry.rev:04d}",
        "journal_rev": entry.rev,
        "prev": entry.prev,
        "at": iso(entry.at),
        **entry.body,
        "sig": entry.sig,
    }
