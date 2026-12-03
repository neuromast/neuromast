"""Admit native operations and keep run identity across process lifetimes."""

import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .config import (
    DELEGATED_CONFIG,
    DELEGATED_STATE,
    Installation,
    Obj,
    canonical,
    digest,
    input_validator,
)
from .stdio import MASK, Node, Refusal, part

BUDGET = "on_ms_per_min"
PERIOD_MS = 60_000
# Every limit this adapter holds, by output type: the challenge caps `max_window_ms`, the write
# checks `apply_ms` and `settle_ms` against the deadline and `pulse_bound` and `_pulse_charge`
# the rest, and `read` waits `correlate_wait_ms`. A sheet naming any other limit names this
# adapter as the enforcer of something it does not hold, so the adapter refuses to start.
LIMITS = {
    "pulse": {"max_window_ms", "settle_ms", "apply_ms", "max_on_ms", BUDGET, "correlate_wait_ms"},
    "run": {"max_window_ms", "settle_ms", "apply_ms", "correlate_wait_ms"},
}


def pulse_bound(limits: Obj) -> int:
    """The longest pulse the sheet allows, derived as the node core derives it."""
    top: int = limits["max_window_ms"] - limits["settle_ms"]
    return min(top, limits["max_on_ms"]) if "max_on_ms" in limits else top


class NotSent(OSError):
    """The link failed before anything was published to the equipment: nothing can have run."""


@dataclass(frozen=True)
class Status:
    state: str  # idle, running, paused or unknown
    job: str | None
    pack: list[Obj]


@dataclass
class Acknowledgement:
    native: Obj
    job: str | None = None
    running: bool = False


@dataclass(frozen=True)
class NativeRecord:
    state: str
    native: Obj
    job: str | None = None
    result: Obj | None = None


@dataclass(frozen=True)
class NativeStart:
    started_ms: int  # Native log time translated to the journal's clock.
    program: str
    record: NativeRecord


class Controller(Protocol):
    interface: str
    complete_history: bool

    def status(self) -> Status: ...
    def submit(
        self, ref: str, op: str, args: Obj, job: str | None, client_ref: str | None, end: int
    ) -> Acknowledgement: ...
    def lookup(self, client_ref: str) -> NativeRecord | None: ...
    def stop(self, scope: str, cmd: str) -> Obj: ...


class Journal:
    @classmethod
    def for_installation(cls, config: Path, thing: str) -> "Journal":
        """Keep a stable journal in the adapter's writable state directory."""
        path = config.with_name(f"journal-{thing.rsplit(':', 1)[-1]}.sqlite3")
        if config.name == DELEGATED_CONFIG:
            if path.exists():
                raise PermissionError(f"move the existing adapter journal into {DELEGATED_STATE}")
            path = path.parent / DELEGATED_STATE / path.name
        return cls(path)

    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS commands (
                cmd TEXT PRIMARY KEY, ref TEXT, args BLOB, op TEXT, rev INTEGER,
                sent INTEGER, result TEXT, boot TEXT, lost_at INTEGER, ambiguous INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS runs (cmd TEXT PRIMARY KEY, ref TEXT, job TEXT);
            CREATE TABLE IF NOT EXISTS fences (cmd TEXT PRIMARY KEY, ref TEXT);
            CREATE TABLE IF NOT EXISTS released_fences (cmd TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS results (
                handle TEXT PRIMARY KEY, expires INTEGER, data BLOB);
            CREATE TABLE IF NOT EXISTS installation (thing TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS latches (scope TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS pulse_budget (
                boot TEXT, ref TEXT, period INTEGER, rev INTEGER, ms INTEGER,
                PRIMARY KEY (boot, ref, period, rev));
        """)

    def command(self, cmd: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM commands WHERE cmd=?", (cmd,)).fetchone()

    def job(self, cmd: str, ref: str) -> str | None:
        row = self.db.execute("SELECT job FROM runs WHERE cmd=? AND ref=?", (cmd, ref)).fetchone()
        return row[0] if row else None

    def fenced(self, ref: str) -> bool:
        return self.db.execute("SELECT 1 FROM fences WHERE ref=?", (ref,)).fetchone() is not None

    def pulse_spent(self, boot: str, ref: str, period: int) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(ms), 0) FROM pulse_budget WHERE boot=? AND ref=? AND period=?",
            (boot, ref, period),
        ).fetchone()
        return int(row[0])

    def record(
        self, cmd: str, result: Obj, job: str | None = None, *, release: bool = True
    ) -> None:
        with self.db:
            if job is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO runs SELECT cmd,ref,? FROM commands "
                    "WHERE cmd=? AND op='start'",
                    (job, cmd),
                )
            self.db.execute("UPDATE commands SET result=? WHERE cmd=?", (json.dumps(result), cmd))
            if release and result["state"] != "unknown":
                self.db.execute("DELETE FROM fences WHERE cmd=?", (cmd,))


class Instrument(Node):
    def __init__(
        self,
        install: Installation,
        controller: Controller,
        journal: Journal,
        *,
        nonce: Callable[[], str] = lambda: secrets.token_hex(8),
        wall_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        clock: Callable[[], int] | None = None,
        boot: str | None = None,
        rev: int = 0,
        cmds: int = 64,
    ):
        for ref, action in install.actions.items():
            # Other output types are refused at every write, so nothing of theirs can exceed.
            held = LIMITS.get(action["nm:type"])
            if held is not None and (extra := sorted(set(action["nm:limits"]) - held)):
                raise ValueError(
                    f"output {ref} declares limits this adapter does not hold: {extra}"
                )
        super().__init__(install, clock=clock, boot=boot, rev=rev, cmds=cmds)
        with journal.db:
            owner = journal.db.execute("SELECT thing FROM installation").fetchone()
            if owner and owner[0] != install.config.thing:
                raise ValueError("journal belongs to another installation")
            journal.db.execute(
                "INSERT OR IGNORE INTO installation VALUES (?)", (install.config.thing,)
            )
        self.controller = controller
        self.journal = journal
        self.nonce = nonce
        self.wall_ms = wall_ms
        self.admissions: dict[str, tuple[str, str, int]] = {}
        # For each pulse dispatched in this boot, on this clock: while it is accepted or running,
        # when its whole effect window is over; while it is unknown, when its charge lapses.
        self.pulse_ends: dict[str, int] = {}

    def health(self) -> Obj:
        out = super().health()
        out["latched"] = [r[0] for r in self.journal.db.execute("SELECT scope FROM latches")]
        now = self.clock()
        out["tick"] = now & MASK
        # Periods are boot-relative. A prior boot's tally cannot establish this one's remainder.
        recovering = now < PERIOD_MS
        for ref, action in self.install.actions.items():
            budget = action["nm:limits"].get(BUDGET)
            if action["nm:type"] == "pulse" and budget is not None:
                left = (
                    0
                    if recovering
                    else budget - self.journal.pulse_spent(self.boot, ref, now // PERIOD_MS)
                )
                out["left"][ref] = {BUDGET: left}
        if recovering and out["left"]:
            out["inhibited"] = ["budget_lost"]
        return out

    def samples(self, refs: list[str]) -> Obj:
        try:
            status = self.controller.status()
            values = {v["n"]: v for v in status.pack}
        except OSError:
            values = {}
        out: Obj = {"pack": [values[r] for r in refs if r in values]}
        if missing := [{"n": r, "why": "no_response"} for r in refs if r not in values]:
            out["unknown"] = missing
        return out

    def result_handle(self, data: bytes, media: str, ttl_ms: int, handle: str | None = None) -> Obj:
        """Keep the native result accessible across adapter restarts until its expiry."""
        handle = handle or "ev:" + secrets.token_hex(12)
        with self.journal.db:
            now = self.wall_ms()
            self.journal.db.execute("DELETE FROM results WHERE expires<=?", (now,))
            self.journal.db.execute(
                "INSERT INTO results VALUES (?,?,?)", (handle, now + ttl_ms, data)
            )
        return {"handle": handle, "bytes": len(data), "digest": digest(data), "media": media}

    def read(self, params: Obj) -> Obj:
        if "handle" in params:
            handle = params["handle"]
            with self.journal.db:
                self.journal.db.execute("DELETE FROM results WHERE expires<=?", (self.wall_ms(),))
                row = self.journal.db.execute(
                    "SELECT data FROM results WHERE handle=?", (handle,)
                ).fetchone()
            if not row:
                raise Refusal("expired", "handle", enforcer="adapter")
            return {"handle": handle, **part(row[0], params["part"], self.part_size)}
        if "cmd" not in params:
            return super().read(params)
        cmd: str = params["cmd"]
        row = self.journal.command(cmd)
        if not row or row["boot"] != self.boot:
            return {"cmd": cmd, "state": "unknown"}
        result: Obj = json.loads(row["result"])
        action = self.install.actions[row["ref"]]
        if result["state"] != "unknown":
            return result
        if action.get("nm:correlate") != "client_ref":
            return {**result, "native": {"found_by": "none"}}
        try:
            found = self.controller.lookup(cmd)
        except OSError:
            return result
        if found is not None:
            evidence: Obj = {**found.native, "found_by": "client_ref"}
            result = {"cmd": cmd, "state": found.state, "basis": "native", "native": evidence}
            if found.result is not None:
                result["result"] = found.result
            self.journal.record(cmd, result, found.job)
            return result
        remaining = row["sent"] + action["nm:limits"]["correlate_wait_ms"] - self.wall_ms()
        result["native"] = {"found_by": "client_ref", "seen": False}
        if remaining > 0:
            result["settling_ms"] = remaining
        elif self.controller.complete_history:
            result = {"cmd": cmd, "state": "failed", "basis": "native", "native": result["native"]}
            self.journal.record(cmd, result)
        return result

    def settle_start(self, cmd: str, complete_job_list: list[NativeStart]) -> bool:
        """Attribute a lost start using the console's full native log for the dispatch interval."""
        row = self.journal.command(cmd)
        if (
            row is None
            or row["op"] != "start"
            or row["ambiguous"]
            or row["lost_at"] is None
            or json.loads(row["result"])["state"] != "unknown"
        ):
            return False
        starts = [s for s in complete_job_list if row["sent"] <= s.started_ms <= row["lost_at"]]
        if len(starts) > 1:
            with self.journal.db:
                self.journal.db.execute("UPDATE commands SET ambiguous=1 WHERE cmd=?", (cmd,))
            return False
        if not starts or starts[0].program != json.loads(row["args"])["program"]:
            return False
        rec = starts[0].record
        if not rec.job or rec.state not in {"running", "completed", "failed", "cancelled"}:
            return False
        result: Obj = {"cmd": cmd, "state": rec.state, "basis": "native", "native": rec.native}
        if rec.result is not None:
            result["result"] = rec.result
        self.journal.record(cmd, result, rec.job, release=False)
        return True

    def release_fence(self, ref: str) -> None:
        """Console-only release following a fresh, known equipment status."""
        if self.controller.status().state not in {"idle", "running", "paused"}:
            raise Refusal("prereq", "status")
        with self.journal.db:
            self.journal.db.execute("DELETE FROM fences WHERE ref=?", (ref,))

    def owner_request(self, method: str, params: Obj) -> Obj:
        ref, cmd = params["ref"], params["cmd"]
        row = self.journal.command(cmd)
        if row is None or row["ref"] != ref or row["op"] not in ("start", "resume"):
            raise Refusal("unsupported", "cmd")
        if method == "owner.release":
            status = self.controller.status()
            if status.state not in {"idle", "running", "paused"}:
                raise Refusal("prereq", "status")
            with self.journal.db:
                self.journal.db.execute(
                    "INSERT OR IGNORE INTO released_fences SELECT cmd FROM fences WHERE cmd=?",
                    (cmd,),
                )
                if not self.journal.db.execute(
                    "SELECT 1 FROM released_fences WHERE cmd=?", (cmd,)
                ).fetchone():
                    raise Refusal("unsupported", "cmd")
                self.journal.db.execute("DELETE FROM fences WHERE cmd=?", (cmd,))
            return {"released": True, "native_state": status.state}
        action = self.install.actions[ref]
        release_required = (
            self.journal.db.execute("SELECT 1 FROM fences WHERE cmd=?", (cmd,)).fetchone()
            is not None
        )
        if row["ambiguous"]:
            return {"settled": False, "release_required": release_required}
        result: Obj = json.loads(row["result"])
        if result["state"] != "unknown":
            return {"settled": True, "release_required": release_required, "outcome": result}
        if action.get("nm:correlate") == "client_ref":
            found = self.controller.lookup(cmd)
            if found is not None:
                result = {
                    "cmd": cmd,
                    "state": found.state,
                    "basis": "native",
                    "native": found.native,
                }
                if found.result is not None:
                    result["result"] = found.result
                self.journal.record(cmd, result, found.job, release=False)
        elif "starts" in params:
            starts = [
                NativeStart(entry["started_ms"], entry["program"], NativeRecord(**entry["record"]))
                for entry in params["starts"]
            ]
            if self.settle_start(cmd, starts):
                fresh = self.journal.command(cmd)
                assert fresh is not None
                result = json.loads(fresh["result"])
        return {
            "settled": result["state"] != "unknown",
            "release_required": release_required,
            "outcome": result,
        }

    def event(self, cmd: str, state: str, tick: int, native: Obj, **details: Any) -> None:
        progress = {"progress": details.pop("progress")} if "progress" in details else {}
        params: Obj = {
            "kind": "command",
            "cmd": cmd,
            "state": state,
            "basis": "native",
            "tick": tick & MASK,
            **progress,
            "native": native,
            **details,
        }
        self.journal.record(cmd, {k: v for k, v in params.items() if k not in ("kind", "rb")})
        self.notifications.append({"jsonrpc": "2.0", "method": "event", "params": params})

    def _output(self, ref: str) -> Obj:
        action = self.install.actions.get(ref)
        if not action:
            raise Refusal("unsupported", "ref")
        if self.journal.db.execute(
            "SELECT 1 FROM latches WHERE scope=?", (action["nm:stop"],)
        ).fetchone():
            raise Refusal("stop_latched", "ref", retry="after_local_reset")
        return action

    def dispatch(self, method: str, p: Obj) -> Obj | None:
        if method == "hello":
            result = super().dispatch(method, p)
            self.admissions.clear()
            return result
        if method == "challenge":
            ref = p["ref"]
            action = self._output(ref)
            now = self.clock()
            end = now + min(p["ttl_ms"], action["nm:limits"]["max_window_ms"])
            nonce = self.nonce()
            self.admissions[ref] = (p["cmd"], nonce, end)
            return {
                "nonce": nonce,
                "boot": self.boot,
                "rev": self.rev,
                "now": now & MASK,
                "end": end & MASK,
            }
        if method == "write":
            return self._write(p)
        if method == "stop":
            scope = p["scope"]
            domains = {a["nm:stop"] for a in self.install.actions.values()}
            if not domains or (scope != "all" and scope not in domains):
                raise Refusal("unsupported", "scope")
            with self.journal.db:
                self.journal.db.executemany(
                    "INSERT OR IGNORE INTO latches VALUES (?)",
                    [(domain,) for domain in (domains if scope == "all" else {scope})],
                )
            self.admissions.clear()
            self.rev += 1
            try:
                result = self.controller.stop(scope, p["cmd"])
            except OSError:
                result = {"state": "not_reached", "basis": "reported"}
            return {"cmd": p["cmd"], "latched": True, **result, "rev": self.rev}
        return super().dispatch(method, p)

    def _target(self, ref: str, op: str, args: Obj) -> str | None:
        try:
            status = self.controller.status()
        except OSError as exc:
            raise Refusal("prereq", "status") from exc
        if status.state not in {"idle", "paused", "running"}:
            raise Refusal("prereq", "status")
        if op == "start":
            if status.state != "idle":
                raise Refusal("busy", "ref", retry="later", retry_after_ms=30000)
            return None
        if not status.job or status.state == "idle":
            raise Refusal("prereq", "job", enforcer="instrument")
        job = self.journal.job(args["of"], ref) if "of" in args else args["job"]
        if job != status.job or (
            "job" in args
            and self.journal.db.execute(
                "SELECT 1 FROM runs WHERE ref=? AND job=?", (ref, job)
            ).fetchone()
        ):
            raise Refusal("prereq", "job")
        if op not in ({"resume", "cancel"} if status.state == "paused" else {"pause", "cancel"}):
            raise Refusal("prereq", "op")
        return job

    def check_operation(self, ref: str, op: str, record: Obj) -> None:
        """Apply any narrower restrictions imposed by the native transport."""

    def _pulse_charge(
        self, ref: str, duration: int, budget: int, now: int, end: int
    ) -> list[tuple[int, int]]:
        # The adapter cannot see the native onset at admission. Reserve the maximum
        # overlap of the pulse with each period in which it could take effect.
        end = max(now + duration, end)
        charge: list[tuple[int, int]] = []
        for period in range(now // PERIOD_MS, (end - 1) // PERIOD_MS + 1):
            boundary = (period + 1) * PERIOD_MS
            ms = min(duration, min(end, boundary) - max(now, period * PERIOD_MS))
            left = budget - self.journal.pulse_spent(self.boot, ref, period)
            if ms > left:
                raise Refusal(
                    "over_budget",
                    BUDGET,
                    value=ms,
                    bound=left,
                    unit="ms",
                    retry="later",
                    retry_after_ms=boundary - now,
                )
            charge.append((period, ms))
        return charge

    def _pulse_free(self, ref: str, now: int) -> None:
        """Refuse a pulse while an earlier one on this output may be on or is still charged."""
        rows = self.journal.db.execute(
            "SELECT cmd, boot, json_extract(result,'$.state') FROM commands WHERE ref=? "
            "AND json_extract(result,'$.state') IN ('accepted','running','unknown')",
            (ref,),
        ).fetchall()
        for cmd, boot, state in rows:
            # A command from an earlier boot cannot be placed on this clock. It stays recorded
            # as it is, and holds the output for one full budget period of this boot (DC-26).
            until = self.pulse_ends[cmd] if boot == self.boot else PERIOD_MS
            if now < until:
                raise Refusal("busy", "ref", retry="later", retry_after_ms=until - now)
            if boot != self.boot or state == "unknown":
                continue
            # Its window is over: settle it by a fresh native readback, or wait for one.
            if self.read({"cmd": cmd})["state"] in ("accepted", "running"):
                raise Refusal("busy", "ref", retry="later", retry_after_ms=1000)

    def _write(self, p: Obj) -> Obj | None:
        ref, cmd, args = p["ref"], p["cmd"], p["args"]
        row = self.journal.command(cmd)
        if row:
            if (ref, canonical(args)) != (row["ref"], row["args"]):
                raise Refusal("command_conflict", "cmd")
            saved = self.read({"cmd": cmd})
            if saved["state"] == "unknown":
                return None
            return {
                "cmd": cmd,
                "state": saved["state"],
                "rev": row["rev"],
                **{
                    k: saved[k]
                    for k in ("native", "basis")
                    if k in saved
                    and (k != "basis" or saved["state"] in ("completed", "failed", "cancelled"))
                },
                "dup": True,
            }
        action = self._output(ref)
        limits = action["nm:limits"]
        budget: int | None = limits.get(BUDGET) if action["nm:type"] == "pulse" else None
        now = self.clock()
        if budget is not None and now < PERIOD_MS:
            raise Refusal("inhibited", "budget_lost", retry="later", retry_after_ms=PERIOD_MS - now)
        if p["rev"] != self.rev:
            raise Refusal("stale_revision", "rev", retry="new_admission")
        op = args.get("op")
        if action["nm:type"] == "pulse":
            op = "pulse"
        if not isinstance(op, str):
            raise Refusal("prereq", "op")
        record = self.install.qualification(ref, op, self.controller.interface)
        if record is None:
            raise Refusal("unavailable", "op", value=op, retry="after_owner")
        self.check_operation(ref, op, record)
        if action["nm:type"] == "run":
            keys = {"program"} if op == "start" else ({"job"} if "job" in args else {"of"})
            if set(args) != {"op", *keys} or op not in ("start", "resume", "pause", "cancel"):
                raise Refusal("prereq", "args")
        elif action["nm:type"] == "pulse":
            bound = pulse_bound(limits)
            if set(args) != {"for_ms"} or type(args["for_ms"]) is not int:
                raise Refusal("prereq", "args")
            if not 0 < args["for_ms"] <= bound:
                raise Refusal("out_of_range", "for_ms", value=args["for_ms"], bound=bound)
        else:
            raise Refusal("unsupported", "args")
        if op == "start" and self.journal.fenced(ref):
            raise Refusal("fenced", "ref", retry="after_reconcile")
        if "input" in action and not input_validator(canonical(action["input"])).is_valid(args):
            raise Refusal("prereq", "args")
        admission = self.admissions.get(ref)
        charge: list[tuple[int, int]] = []
        if budget is not None:
            pulse_end = now + limits["max_window_ms"]
            if not p.get("dry") and admission is not None and admission[0] == cmd:
                pulse_end = admission[2]
            charge = self._pulse_charge(
                ref, args["for_ms"], budget, now, pulse_end - limits["settle_ms"]
            )
        if op == "pulse":
            self._pulse_free(ref, now)
        job = self._target(ref, op, args) if action["nm:type"] == "run" else None
        db = self.journal.db
        count = db.execute("SELECT count(*) FROM commands WHERE boot=?", (self.boot,)).fetchone()[0]
        evict = None
        if count >= self.cmds:
            evict = db.execute(
                "SELECT cmd FROM commands WHERE boot=? AND json_extract(result,'$.state') "
                "IN ('cancelled','completed','failed') ORDER BY rowid LIMIT 1",
                (self.boot,),
            ).fetchone()
            if evict is None:
                raise Refusal("busy", "cmd", retry="later", retry_after_ms=1000)
        if p.get("dry"):
            return {"cmd": cmd, "dry": True}
        if not admission or admission[:2] != (cmd, p["adm"]["nonce"]):
            raise Refusal("expired", "adm", retry="new_admission")
        end = admission[2]
        delay = limits["apply_ms"]
        if op == "pulse":
            delay += args["for_ms"] + limits["settle_ms"]
        if end & MASK != p["adm"]["end"] or self.clock() + delay >= end:
            raise Refusal("expired", "adm.end", retry="new_admission")
        unknown = {"cmd": cmd, "state": "unknown"}
        if op == "pulse":
            self.pulse_ends[cmd] = self.clock() + PERIOD_MS
        with db:
            if evict:
                db.execute("DELETE FROM commands WHERE cmd=?", (evict[0],))
            db.execute(
                "INSERT INTO commands(cmd,ref,args,op,rev,sent,result,boot) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    cmd,
                    ref,
                    canonical(args),
                    op,
                    self.rev + 1,
                    self.wall_ms(),
                    json.dumps(unknown),
                    self.boot,
                ),
            )
            if op in ("start", "resume"):
                db.execute("INSERT INTO fences VALUES (?,?)", (cmd, ref))
            if charge:
                db.execute(
                    "DELETE FROM pulse_budget WHERE boot<>? OR period<?",
                    (self.boot, now // PERIOD_MS),
                )
                db.executemany(
                    "INSERT INTO pulse_budget VALUES (?,?,?,?,?)",
                    [(self.boot, ref, period, self.rev + 1, ms) for period, ms in charge],
                )
        self.admissions.clear()
        client_ref = cmd if action.get("nm:correlate") == "client_ref" else None
        try:
            if self.clock() + delay >= end:
                raise Refusal("expired", "adm.end", retry="new_admission")
            ack = self.controller.submit(ref, op, args, job, client_ref, end & MASK)
        except (Refusal, NotSent) as exc:
            # An explicit pre-effect rejection proves the reservation was unused.
            self.pulse_ends.pop(cmd, None)
            with db:
                db.execute("DELETE FROM commands WHERE cmd=?", (cmd,))
                db.execute("DELETE FROM fences WHERE cmd=?", (cmd,))
                if charge:
                    db.execute(
                        "DELETE FROM pulse_budget WHERE boot=? AND ref=? AND rev=?",
                        (self.boot, ref, self.rev + 1),
                    )
            if isinstance(exc, NotSent):
                raise Refusal("unavailable", "link", retry="later", retry_after_ms=1000) from exc
            raise
        except OSError:
            with db:
                db.execute("UPDATE commands SET lost_at=? WHERE cmd=?", (self.wall_ms(), cmd))
            self.rev += 1
            return None
        self.rev += 1
        if op == "pulse":
            self.pulse_ends[cmd] = self.clock() + delay
        state = "running" if ack.running else "accepted"
        self.journal.record(
            cmd, {"cmd": cmd, "state": state, "basis": "native", "native": ack.native}, ack.job
        )
        return {"cmd": cmd, "state": state, "rev": self.rev, "native": ack.native}
