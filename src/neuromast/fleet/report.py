"""Summarize one revision from recorded site events, without touching a device.

Only allowlisted counts, identifiers, timings and states can leave this module. An
observation reported by a driver is not independent evidence of a physical setup.
"""

import json
import sqlite3
from collections.abc import Iterable

from .schema import Obj, Program


def _time(series: Obj, duration: int | None) -> None:
    if duration is None:
        return  # No timing evidence for an older result.
    series["n"] = series.get("n", 0) + 1
    series["min"] = min(series.get("min", duration), duration)
    series["max"] = max(series.get("max", duration), duration)


def _step(op: str, current: Obj) -> Obj:
    return {
        "op": op,
        "current": current.get("state", "unavailable"),
        "age_ms": current.get("age_ms"),
        "fresh_simulated": 0,
        "fresh_reported": 0,
        "unknown": 0,
        "losses": 0,
        "recoveries": 0,
        "work_ms": {},
    }


def _sample(steps: Obj, before: dict[str, str], data: Obj) -> None:
    facts = data.get("facts", {})
    for name, item in steps.items():
        if name not in facts:
            # A missing event is not an observed transition across a failure.
            before.pop(name, None)
            continue
        fact = facts[name]
        state = fact["state"]
        previous = before.get(name)
        if state == "fresh":
            item["fresh_simulated" if fact["simulated"] else "fresh_reported"] += 1
            item["recoveries"] += int(previous == "unknown")
            if item["op"] == "generate":
                gpu = fact.get("gpu_bytes")
                key = "unreported" if gpu is None else "positive" if gpu > 0 else "zero"
                counts = item.setdefault(
                    "gpu_allocation", {"positive": 0, "zero": 0, "unreported": 0}
                )
                counts[key] += 1
        else:
            item["unknown"] += 1
            item["losses"] += int(previous == "fresh")
        before[name] = state
        _time(item["work_ms"], data.get("work_ms", {}).get(name))


def summarize(
    revision: str,
    program: Program,
    status: Obj,
    approval: str,
    rows: Iterable[sqlite3.Row],
    *,
    unconfirmed: bool,
) -> Obj:
    active = status["active"] == revision
    latest: Obj = status.get("last", {}).get("facts", {}) if active else {}
    steps = {name: _step(step.op, latest.get(name, {})) for name, step in program.steps.items()}
    window: Obj = {"first_seq": None, "last_seq": None, "truncated": False}
    result: Obj = {
        "version": 1,
        "source": "retained_site_events",
        "revision": revision,
        "as_of": status["as_of"],
        "health": status["health"] if active else "inactive",
        "approval": approval,
        "window": window,
        "activation": {"ok": 0, "failed": 0, "cancelled": 0, "elapsed_ms": {}},
        "samples": {"ok": 0, "degraded": 0, "failed": 0, "cancelled": 0, "elapsed_ms": {}},
        "scheduled_samples": 0,
        "sampling_stops": 0,
        "model_checks": {"passed": 0, "failed": 0},
        "unconfirmed": unconfirmed,
        "steps": steps,
        "physical_verification": "requires_separate_witness",
    }
    before: dict[str, str] = {}
    for row in rows:
        if window["first_seq"] is None:
            window.update(first_seq=row["seq"], truncated=row["seq"] > 1)
        window["last_seq"] = row["seq"]
        if row["revision"] != revision:
            continue
        action = row["action"]
        if action == "stop":
            result["sampling_stops"] += 1
        if action in ("stop", "revoke", "acknowledge"):
            before.clear()
        if action not in ("deploy", "rollback", "run"):
            continue
        data = json.loads(row["result"])
        outcome = data["outcome"]
        counts = result["samples" if action == "run" else "activation"]
        counts[outcome] += 1
        _time(counts["elapsed_ms"], data.get("elapsed_ms"))
        result["scheduled_samples"] += int(data.get("scheduled") is True)
        for check in data.get("checks", []):
            result["model_checks"]["passed" if check["passed"] else "failed"] += 1
        if action != "run":
            if outcome != "ok":
                continue  # A rejected candidate never supplied readings to the running site.
            before.clear()
        if outcome != "cancelled":
            _sample(steps, before, data)
    return result
