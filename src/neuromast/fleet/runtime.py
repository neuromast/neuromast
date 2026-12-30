"""Durable, single-writer deployment slots. Device I/O never holds a database transaction."""

import fcntl
import json
import os
import sqlite3
import stat
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from neuromast.gateway.times import iso, system_clock
from neuromast.private_file import private_opener

from .cycle import Cycle, Offline, Unavailable
from .ledger import SCHEMA, Ledger
from .managed import ManagedError, Runtimes
from .overview import clock_ready, cycle_advice, overview, reviewed_change
from .plan import Plan
from .preflight import preflight, require_installed_models
from .readiness import readiness
from .report import summarize
from .schema import Obj, Program, Replay, Site, decode

SETUP = """
CREATE TABLE IF NOT EXISTS plans (
    revision TEXT PRIMARY KEY, program TEXT NOT NULL,
    approved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS revocations (
    revision TEXT PRIMARY KEY REFERENCES plans(revision), generation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS slot (
    id INTEGER PRIMARY KEY CHECK (id=1), active TEXT, previous TEXT,
    epoch INTEGER NOT NULL DEFAULT 0, running INTEGER NOT NULL DEFAULT 0,
    last_io INTEGER NOT NULL DEFAULT 0, last_at TEXT, last_result TEXT
);
INSERT OR IGNORE INTO slot (id) VALUES (1);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL,
    revision TEXT, result TEXT NOT NULL
);
"""


def initialize(home: Path, site: Site) -> None:
    contents = site.model_dump_json(indent=2) + "\n"
    if len(contents.encode()) > 131072:
        contents = site.model_dump_json(exclude_defaults=True) + "\n"
    if len(contents.encode()) > 131072:
        raise ValueError("the serialized inventory exceeds 128 KiB")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private(home)
    fd = os.open(home / "site.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write(contents)


def _private(home: Path) -> None:
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("use a private fleet directory owned by this account (mode 700)")


def _state_file(path: Path) -> Path:
    """Create private state even under a permissive umask. Keep existing files in place.

    Closing a second descriptor for a live SQLite file could drop this process's
    outstanding locks. Only open files we create here. Inspect older files by name
    inside the already checked private site directory.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise PermissionError("use a regular fleet state file owned by this account") from None
        if info.st_mode & 0o077:
            path.chmod(info.st_mode & 0o600, follow_symlinks=False)
    else:
        os.close(fd)
    return path


@dataclass(frozen=True)
class _Attempt:
    """The start record and checks that must survive the gap between transactions."""

    action: str
    plan: Plan
    started: int
    generation: tuple[int, int]
    operation: str
    tracked: bool
    scheduled: bool


class Fleet:
    """Open one connection per CLI or MCP operation. The owner provisions its private home."""

    def __init__(self, home: Path, *, available: Callable[[], bool] | None = None):
        # A hosted operation may lose its grant while a device is replying.
        # Callers which share a gateway pass a live check, never a cached scope.
        self.available = available or (lambda: True)
        if not home.exists():
            raise ValueError("initialize this home with fleet init")
        _private(home)
        self.home = home
        self.db = sqlite3.connect(_state_file(home / "fleet.sqlite"), timeout=5)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript(SETUP + SCHEMA)
            self.ledger = Ledger(self.db)
        except sqlite3.Error:
            self.db.close()
            raise

    @contextmanager
    def _snapshot(self, *, may_expire: bool = False) -> Generator[None]:
        """A status cursor describes exactly the site state read in this transaction."""
        if self.db.in_transaction:
            yield
        else:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE" if may_expire else "BEGIN")
                yield

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.db.close()

    def site(self) -> Site:
        with open(self.home / "site.json", "rb", opener=private_opener) as stream:
            return Site.model_validate(decode(stream.read(131073)))

    def _slot(self) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM slot WHERE id=1").fetchone()

    def _generation(self, revision: str) -> tuple[int, int]:
        """Track global stops and this revision's revocations in one snapshot."""
        row = self.db.execute(
            "SELECT slot.epoch, COALESCE(r.generation, 0) FROM slot "
            "LEFT JOIN revocations AS r ON r.revision=? WHERE slot.id=1",
            (revision,),
        ).fetchone()
        return row[0], row[1]

    def _event(self, action: str, revision: str | None, result: Obj) -> Obj:
        at = iso(system_clock())
        seq = self.db.execute(
            "INSERT INTO events(at,action,revision,result) VALUES(?,?,?,?)",
            (at, action, revision, json.dumps(result, allow_nan=False)),
        ).lastrowid
        assert seq is not None
        self.db.execute("DELETE FROM events WHERE seq<=?", (seq - 256,))
        # A pending receipt survives history rotation until an owner checks the site.
        self.db.execute("DELETE FROM receipts WHERE completed<=?", (seq - 256,))
        return {"seq": seq, "at": at, "action": action, "revision": revision, **result}

    def history(self, limit: int = 10) -> list[Obj]:
        if not 1 <= limit <= 50:
            raise ValueError("choose 1 to 50 events")
        rows = self.db.execute("SELECT * FROM events ORDER BY seq DESC LIMIT ?", (limit,))
        return [{**dict(row), "result": json.loads(row["result"])} for row in rows]

    def report(self, revision: str | None = None) -> Obj:
        """The retained evidence for one revision, with no sensor values or private bindings."""
        with self._snapshot(may_expire=True):
            status = self.status()
            requested = revision if revision is not None else status["active"]
            if not requested:
                raise ValueError("no active program, supply a revision from fleet history")
            row = self.db.execute("SELECT * FROM plans WHERE revision=?", (requested,)).fetchone()
            if not row:
                raise ValueError("unknown revision, inspect fleet history")
            program = Program.model_validate_json(row["program"])
            approval = {-1: "revoked", 0: "no_explicit_approval", 1: "approved"}[row["approved"]]
            rows = self.db.execute("SELECT seq, action, revision, result FROM events ORDER BY seq")
            running = status.get("in_progress", {}).get("operation")
            pending = self.ledger.pending(revision=requested, exclude=running)
            return summarize(requested, program, status, approval, rows, unconfirmed=bool(pending))

    def changes(self, after: str, limit: int = 10) -> Obj:
        with self._snapshot():
            return self.ledger.changes(after, limit)

    def receipt(self, operation: str) -> Obj:
        return self.ledger.receipt(operation)

    def _get(self, revision: str) -> tuple[Plan, bool | None]:
        row = self.db.execute("SELECT * FROM plans WHERE revision=?", (revision,)).fetchone()
        if row is None:
            raise ValueError("unknown revision, plan the program first")
        plan = Plan.build(self.site(), Program.model_validate_json(row["program"]))
        if plan.revision != revision:
            raise ValueError("the inventory or compiler changed, plan a new revision")
        return plan, {0: None, 1: True, -1: False}[row["approved"]]

    def plan(self, program: Program) -> Obj:
        plan = Plan.build(self.site(), program)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if (
                self.db.execute("SELECT 1 FROM plans WHERE revision=?", (plan.revision,)).fetchone()
                is None
            ):
                if self.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0] >= 256:
                    raise ValueError(
                        "revision store full, archive this home and initialize another"
                    )
                self.db.execute(
                    "INSERT INTO plans(revision,program) VALUES(?,?)",
                    (plan.revision, program.model_dump_json()),
                )
                self._event("plan", plan.revision, {"name": program.name})
        return self.review(plan.revision)

    def review(self, revision: str, *, owner: bool = False) -> Obj:
        with self._snapshot(may_expire=True):
            plan, approved = self._get(revision)
            state_id = self.ledger.current()["state_id"]
            slot = self._slot()
            changes = reviewed_change(self.db, plan, slot["active"])
            advice = cycle_advice(
                busy=self._locked("runner.lock"), pending=self.ledger.pending() is not None
            )
            if not advice and slot["running"] and slot["active"] == revision:
                # Review and preflight should lead to the same recovery as status.
                status = self.status()
                if status["health"] != "healthy":
                    advice = status["next"]
        ready = plan.local_only if approved is None else approved
        result = {
            **plan.describe(),
            "state_id": state_id,
            "changes": changes,
            "approved": approved is True,
            "revoked": approved is False,
            "requires_owner": not plan.local_only or approved is False,
            "next": advice or ("deploy" if ready else "owner_review"),
        }
        if owner:
            result.update(site=plan.site.model_dump(), board_programs=plan.scripts)
        return result

    def replay(self, request: Replay) -> Obj:
        plan, _ = self._get(request.revision)
        return {
            "revision": request.revision,
            "mode": "replay",
            "facts": Offline(plan, request).run(),
        }

    def preflight(self, revision: str) -> Obj:
        plan, _ = self._get(revision)
        checks = preflight(plan)
        # Approval and activation can change while waiting for the local model inventory.
        with self._snapshot(may_expire=True):
            review = self.review(revision)
            slot = self._slot()
        if slot["running"] and slot["active"] == revision:
            require_installed_models(checks)
        if not plan.local_only and not clock_ready(slot, system_clock()):
            checks.append(
                {
                    "device": "host",
                    "dependency": "clock",
                    "ok": False,
                    "detail": "synchronize the host clock before sampling",
                }
            )
        return {
            "revision": revision,
            "checks": checks,
            "readiness": readiness(plan, checks),
            "next": "resolve_checks" if any(not c["ok"] for c in checks) else review["next"],
        }

    def authorize(self, revision: str, *, approve: bool) -> Obj:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if approve:
                self._get(revision)
            changed = self.db.execute(
                "UPDATE plans SET approved=? WHERE revision=?", (1 if approve else -1, revision)
            )
            if not changed.rowcount:
                raise ValueError("unknown revision")
            if not approve:
                # Re-approval must not revive an attempt started before this revocation.
                self.db.execute(
                    "INSERT INTO revocations (revision, generation) VALUES (?, 1) "
                    "ON CONFLICT(revision) DO UPDATE SET generation=generation+1",
                    (revision,),
                )
                self.db.execute("UPDATE slot SET running=0 WHERE active=?", (revision,))
                self.ledger.rotate()
            return self._event("approve" if approve else "revoke", revision, {"approved": approve})

    def stop(self) -> Obj:
        """Invalidate even an in-flight deployment. A new deploy is required to resume."""
        with self.db:
            self.db.execute("UPDATE slot SET running=0, epoch=epoch+1")
            self.ledger.rotate()
            return self._event("stop", self._slot()["active"], {"running": False})

    def acknowledge(self, operation: str) -> Obj:
        """End an orphaned attempt after a local inspection. Never mark it successful."""
        with self._exclusive(), self.db:
            self.db.execute("BEGIN IMMEDIATE")
            pending = self.ledger.pending()
            if not pending or pending["operation"] != operation:
                raise ValueError("use the unconfirmed operation ID from fleet status")
            # Only inspection establishes an upper bound on when interrupted I/O ended.
            self.db.execute(
                "UPDATE slot SET running=0, epoch=epoch+1, last_io=MAX(last_io,?)",
                (system_clock(),),
            )
            event = self._event(
                "acknowledge",
                pending["revision"],
                {
                    "operation": operation,
                    "confirmed": False,
                    "running": False,
                    "next": (
                        "inspect_unconfirmed_operation"
                        if self.ledger.pending(exclude=operation)
                        else "review_before_restart"
                    ),
                },
            )
            self.ledger.acknowledge(operation, event["seq"])
            return event

    def status(self, since: str | None = None) -> Obj:
        with self._snapshot(may_expire=True):
            return overview(
                self._slot(), self.ledger, self._get, self._locked, system_clock(), since
            )

    def _locked(self, name: str) -> bool:
        with open(_state_file(self.home / name), "a", opener=private_opener) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    @contextmanager
    def supervisor(self) -> Generator[None]:
        with open(_state_file(self.home / "watch.lock"), "a", opener=private_opener) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("a supervisor already watches this fleet") from None
            yield

    @contextmanager
    def _exclusive(self) -> Generator[None]:
        with open(_state_file(self.home / "runner.lock"), "a", opener=private_opener) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("a cycle is already running, check fleet status") from None
            yield

    def deploy(self, revision: str, *, if_state: str | None = None, agent: bool = False) -> Obj:
        return self._execute("deploy", revision, if_state, agent)

    def rollback(self, revision: str, *, if_state: str | None = None, agent: bool = False) -> Obj:
        return self._execute("rollback", revision, if_state, agent)

    def run(self, revision: str, *, if_state: str | None = None) -> Obj:
        return self._execute("run", revision, if_state, False)

    def scheduled(self, revision: str, last_at: str) -> Obj:
        """A watcher never samples over a newer result it has not seen."""
        return self._execute("run", revision, None, False, scheduled_after=last_at)

    def _execute(
        self,
        action: str,
        revision: str,
        if_state: str | None,
        agent: bool,
        *,
        scheduled_after: str | None = None,
    ) -> Obj:
        """Hold the runner lock across both commits, with device work between them."""
        if not self.available():
            raise PermissionError("session unavailable before starting the operation")
        with self._exclusive():
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                attempt = self._start_cycle(action, revision, if_state, agent, scheduled_after)
            if not isinstance(attempt, _Attempt):
                return attempt  # A previous receipt or an already active deployment.

            # A transient loss is final for this attempt, even if a driver treats a
            # failed check as optional or the grant is restored before publication.
            cancelled = False

            def current() -> bool:
                nonlocal cancelled
                cancelled = cancelled or not self.available() or not self._unchanged(attempt)
                return not cancelled

            began = time.monotonic_ns()
            cycle = Cycle(attempt.plan, current)
            runtimes = Runtimes(current)
            try:
                with runtimes:
                    cycle.runtimes = runtimes
                    if action != "run":
                        cycle.prepare()
                    facts = cycle.run()
                result: Obj = {"facts": facts}
            except (Unavailable, ManagedError) as error:
                result = {"outcome": "failed", "reason": str(error)}
            elapsed = (time.monotonic_ns() - began) // 1_000_000
            # Never hold the SQLite writer while calling another authority.
            granted = not cancelled and self.available()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if not granted or not self._unchanged(attempt):
                    result = {"outcome": "cancelled"}
                return self._finish_cycle(attempt, cycle, runtimes, result, elapsed)

    def _start_cycle(
        self,
        action: str,
        revision: str,
        if_state: str | None,
        agent: bool,
        scheduled_after: str | None,
    ) -> _Attempt | Obj:
        """In the opening transaction, resolve retries or reserve a new operation."""
        # Read approval and both generations in one snapshot. A concurrent
        # revocation must either prevent this start or cancel it in flight.
        # Resolve a lost reply before checking whether the action is still possible.
        if if_state is not None:
            previous = self.ledger.check(action, revision, if_state, agent=agent)
            if previous is not None:
                return previous
        plan, approved = self._get(revision)
        if approved is False or (not plan.local_only and approved is None):
            raise PermissionError("owner approval required for this exact revision")
        slot = self._slot()
        if action == "run" and (not slot["running"] or slot["active"] != revision):
            raise ValueError("run needs the active, running revision")
        if scheduled_after is not None and scheduled_after != slot["last_at"]:
            raise ValueError("a newer sample already satisfied this interval")
        if action == "rollback" and revision != slot["previous"]:
            raise ValueError("rollback needs the previous revision from status")
        started = system_clock()
        if not plan.local_only and not clock_ready(slot, started):
            raise ValueError("synchronize the host clock before sampling")
        if self.ledger.pending():
            raise PermissionError("owner inspection required after an unconfirmed operation")
        if action == "deploy" and slot["running"] and slot["active"] == revision:
            return {
                "revision": revision,
                "outcome": "already_active",
                "next": "read_status",
            }
        # An already active deployment above needs no new review or device call.
        if if_state is None:
            self.ledger.check(action, revision, None, agent=agent)
        generation = self._generation(revision)
        if not plan.local_only:
            due = slot["last_io"] + plan.site.min_interval_s * 1000
            if due > started:
                raise ValueError(f"device cooldown, retry in {due - started} ms")
            self.db.execute("UPDATE slot SET last_io=?", (started,))
        tracked = action != "run" or if_state is not None
        operation = self.ledger.reserve(tracked=tracked)
        start = self._event("started", revision, {"operation": action, "operation_id": operation})
        self.ledger.record_start(start)
        return _Attempt(
            action=action,
            plan=plan,
            started=started,
            generation=generation,
            operation=operation,
            tracked=tracked,
            scheduled=scheduled_after is not None,
        )

    def _unchanged(self, attempt: _Attempt) -> bool:
        """Check local state between device calls and again in the closing transaction."""
        if not attempt.plan.local_only and system_clock() < attempt.started:
            return False
        if self._generation(attempt.plan.revision) != attempt.generation:
            return False
        try:
            return self.site() == attempt.plan.site
        except (ValueError, OSError):
            # Losing the inventory cancels this attempt just like a different binding.
            return False

    def _finish_cycle(
        self, attempt: _Attempt, cycle: Cycle, runtimes: Runtimes, result: Obj, elapsed: int
    ) -> Obj:
        """Publish the slot, evidence and receipt in the same transaction."""
        action = attempt.action
        revision = attempt.plan.revision
        if "facts" in result:
            # A slow runtime shutdown or grant check can outlive the inputs.
            cycle.clock.age(result["facts"], system_clock())
            healthy = all(f["state"] == "fresh" for f in result["facts"].values())
            result.update(outcome="ok" if healthy else "degraded", work_ms=cycle.work_ms)
        if action != "run" and result["outcome"] != "cancelled":
            if result["outcome"] == "ok":
                self.db.execute(
                    "UPDATE slot SET previous=CASE "
                    "WHEN active=? THEN previous ELSE active END, "
                    "active=?, running=1, epoch=epoch+1",
                    (revision, revision),
                )
            else:
                result["outcome"] = "failed"
        result["elapsed_ms"] = elapsed
        if attempt.scheduled:
            result["scheduled"] = True
        if cycle.checks and result["outcome"] != "cancelled":
            result["checks"] = cycle.checks
        if report := runtimes.report():
            result["runtimes"] = report
        # Only a tracked completion offers a lasting receipt under "operation".
        result["operation" if attempt.tracked else "operation_id"] = attempt.operation
        event = self._event(action, revision, result)
        self.ledger.finish(attempt.operation, event, tracked=attempt.tracked)
        if attempt.tracked:
            event["state_id"] = self.ledger.current()["state_id"]
        if result["outcome"] != "cancelled" and (action == "run" or result["outcome"] == "ok"):
            self.ledger.remember(result, replace=action != "run")
            cached = cycle.clock.cache(result, self._slot() if action == "run" else None)
            self.db.execute(
                "UPDATE slot SET last_at=?, last_result=?",
                (event["at"], cached),
            )
        if not attempt.plan.local_only:
            self.db.execute("UPDATE slot SET last_io=MAX(last_io,?)", (system_clock(),))
        return event
