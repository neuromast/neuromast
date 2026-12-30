"""One status view for local operators, the supervisor and agent clients."""

import json
import sqlite3
from collections.abc import Callable

from neuromast.gateway.times import Clock, iso, parse_iso

from . import freshness
from .ledger import Ledger
from .plan import Plan
from .schema import Obj, Program, fingerprint


def clock_ready(slot: sqlite3.Row, now: int) -> bool:
    """The Zero may boot with a clock behind its last sample."""
    last = parse_iso(slot["last_at"]) if slot["last_at"] else 0
    return now >= max(slot["last_io"], last)


def reviewed_change(db: sqlite3.Connection, plan: Plan, active: str | None) -> Obj:
    """A short, deterministic diff. The program and operations remain the approval basis."""
    new = plan.program.model_dump()
    old: Obj = {}
    if active:
        row = db.execute("SELECT program FROM plans WHERE revision=?", (active,)).fetchone()
        if row:
            old = json.loads(row["program"])
    changed = False
    if active:
        try:
            changed = Plan.build(plan.site, Program.model_validate(old)).revision != active
        except ValueError:
            changed = True
    before: Obj = old.get("steps", {})
    after: Obj = new["steps"]
    return {
        "base": active,
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(k for k in after.keys() & before.keys() if after[k] != before[k]),
        "settings": sorted(k for k in new if k != "steps" and new[k] != old.get(k)),
        "bindings_changed": changed,
    }


def _decorate(status: Obj, facts: Obj, known: Obj, now: int, trusted: set[str]) -> None:
    # Historical facts stay in history. A stopped or reconfigured site has no live output.
    inactive = not status["running"] or not status["enabled"] or "unconfirmed" in status
    for name, fact in facts.items():
        if inactive:
            fact.update(state="unknown", value=None, reason="site_inactive")
        if fact["state"] == "fresh":
            fact["age_ms"] = now - parse_iso(fact["observed"])
            continue
        status["issues"][name] = fact["reason"]
        # Keep history separate from the current value. Never derive a new fact from it.
        if not inactive and name in known:
            last = known[name]
            elapsed = now - parse_iso(last["observed"])
            fact["last_valid"] = last | {
                "age_ms": elapsed if name in trusted and elapsed >= 0 else None
            }


def _health(status: Obj) -> str:
    if "unconfirmed" in status and not status["busy"]:
        return "unconfirmed"
    if not status["active"]:
        return "idle"
    if not status["running"]:
        return "stopped"
    if not status["enabled"] or not status["clock_ready"]:
        return "blocked"
    if status["issues"] or status.get("last", {}).get("outcome") != "ok":
        return "degraded"
    return "healthy"


def cycle_advice(*, busy: bool, pending: bool) -> str | None:
    """A live runner can still finish. Only an interrupted cycle needs owner inspection."""
    if busy:
        return "wait_for_cycle"
    if pending:
        return "inspect_unconfirmed_operation"
    return None


def _next(status: Obj) -> str:
    if not status["clock_ready"]:
        return "synchronize_host_clock"
    if advice := cycle_advice(busy=status["busy"], pending="unconfirmed" in status):
        return advice
    if status["health"] == "idle":
        return "review_or_plan"
    if status["health"] == "stopped":
        return "review_before_restart"
    if status["health"] == "blocked":
        return "review_site_and_replan"
    if status["health"] == "degraded":
        # A clean cycle that later aged out needs a new reading. Testing or
        # redeploying the already-active revision cannot refresh the cache.
        expired = set(status["issues"].values()) == {"expired_or_clock_changed"}
        if expired and status.get("last", {}).get("outcome") == "ok":
            return "wait_for_next_sample" if status["watching"] else "run_once_or_start_watcher"
        return "inspect_missing_inputs"
    return "monitor" if status["watching"] else "run_once_or_start_watcher"


def overview(
    slot: sqlite3.Row,
    ledger: Ledger,
    get: Callable[[str], tuple[Plan, bool | None]],
    locked: Callable[[str], bool],
    wall: Clock,
    since: str | None,
) -> Obj:
    # Take both timestamps before site validation or lock checks can delay the view.
    now, tick = freshness.read_pair(wall)
    control = ledger.current()
    active = slot["active"]
    ready = clock_ready(slot, now)
    status: Obj = {
        "issues": {},
        "next_sample_at": None,
        "clock_ready": ready,
        "active": active,
        "previous": slot["previous"],
        "running": bool(slot["running"]),
        "watching": locked("watch.lock"),
        "busy": locked("runner.lock"),
        "state_id": control["state_id"],
        "cursor": ledger.cursor(),
    }
    if pending := ledger.pending():
        status["in_progress" if status["busy"] else "unconfirmed"] = pending
    if active:
        try:
            plan, approved = get(active)
        except (ValueError, OSError):
            status.update(enabled=False)
        else:
            status.update(
                name=plan.program.name,
                interval_s=plan.program.interval_s,
                enabled=plan.local_only if approved is None else approved,
            )
            if status["running"] and status["enabled"] and ready and not status["busy"]:
                limit = 0 if plan.local_only else slot["last_io"] + plan.site.min_interval_s * 1000
                status["cooldown_ms"] = max(0, limit - now)
                if status["watching"] and "unconfirmed" not in status:
                    due = parse_iso(slot["last_at"]) + plan.program.interval_s * 1000
                    status["next_sample_at"] = iso(max(due, limit))
        if slot["last_result"]:
            result, trusted = freshness.current(ledger.db, slot, now, tick, ready=ready)
            _decorate(
                status, result.get("facts", {}), json.loads(control["last_valid"]), now, trusted
            )
            status.update(last_at=slot["last_at"], last=result)
    status["health"] = _health(status)
    status["next"] = _next(status)
    # A cursor alone cannot see a clock jump, an expiry, or a watcher leaving.
    # Leave out changing ages but include transitions to/from an active cooldown.
    view = fingerprint(
        {
            **{k: v for k, v in status.items() if k not in ("last", "cooldown_ms")},
            "cooling": bool(status.get("cooldown_ms")),
            "age_unknown": sorted(
                name
                for name, fact in status.get("last", {}).get("facts", {}).items()
                if "last_valid" in fact and fact["last_valid"]["age_ms"] is None
            ),
        }
    )
    if since == view:
        return {"unchanged": True, "view": view, "as_of": iso(now)}
    return status | {"view": view, "as_of": iso(now)}


_INSTRUCTIONS: dict[str, tuple[str, ...]] = {
    "synchronize_host_clock": ("Synchronize the host clock, then read status again.", "status"),
    "wait_for_cycle": ("Wait for the current cycle, then check status.", "status"),
    "inspect_unconfirmed_operation": (
        "Only the owner can acknowledge OPERATION after inspecting the devices locally. "
        "Check status again before restarting.",
        "acknowledge OPERATION",
        "status",
    ),
    "review_or_plan": ("Find a staged revision in history or plan a new program.", "history"),
    "review_before_restart": (
        "Review the desired revision before deploying it to resume sampling.",
        "review REVISION",
    ),
    "review_site_and_replan": (
        "Check the inventory, then plan and review a new revision.",
        "inventory",
    ),
    "inspect_missing_inputs": (
        "Check the issues in status and preflight the active revision.",
        "status",
        "preflight REVISION",
    ),
    "monitor": (
        "The watcher is sampling. This command disables future samples. "
        "Use the local stop for physical outputs.",
        "stop",
    ),
    "run_once_or_start_watcher": (
        "After cooldown, sample once or start a watcher. Use the state_id from status for STATE.",
        "run REVISION --if-state STATE",
        "watch",
    ),
    "wait_for_next_sample": ("Wait for the next scheduled sample, then check status.", "status"),
}


def _scalar(value: object) -> str:
    """Escape all terminal control characters, including those in a peer's unit."""
    text = json.dumps(value, ensure_ascii=True, allow_nan=False)
    return text if len(text) <= 84 else text[:80] + '..."'


def render(status: Obj) -> str:
    """A concise terminal view of the same snapshot exposed over MCP."""
    program = status.get("name", "No active program")
    watcher = "watcher running" if status["watching"] else "no watcher"
    lines = [f"{program}   {status['health']}   {watcher}", status["as_of"]]
    if status["active"]:
        lines.append("Revision  " + status["active"])
    for key, fact in status.get("last", {}).get("facts", {}).items():
        label = fact["kind"] + (" simulated" if fact["simulated"] else "")
        # Only public inventory and graph names. A producer can include a hardware ID.
        if device := fact.get("device"):
            label += f" via {device}"
        if inputs := fact.get("inputs"):
            label += " from " + ", ".join(inputs)
        if fact["state"] == "fresh":
            value = _scalar(fact["value"])
            if "unit" in fact:
                value += " " + _scalar(fact["unit"])
            value += f"   {fact['age_ms'] / 1000:.1f} s old"
        else:
            value = "unknown   " + fact["reason"]
            previous = fact.get("last_valid")
            if previous and previous["age_ms"] is not None:
                value += f"   last valid {previous['age_ms'] / 1000:.1f} s ago"
        lines.append(f"  {key:<16} {value}   {label}")
    if "unconfirmed" in status:
        lines.append("Unconfirmed operation  " + status["unconfirmed"]["operation"])
    if status.get("next_sample_at"):
        lines.append("Next sample  " + status["next_sample_at"])
    advice, *commands = _INSTRUCTIONS[status["next"]]
    lines.extend((advice, "Replace SITE with this site's directory."))
    lines.extend(f"  neuromast fleet --home SITE {command}" for command in commands)
    return "\n".join(lines)
