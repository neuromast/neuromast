"""One site, one deployment state and a bounded log of operation receipts.

A state ID is an optimistic concurrency check, never a grant or an approval. Persist
its consumption before the first device call. A missing reply cannot authorize a
second deployment, even after the old receipt has fallen out of the log.
"""

import json
import re
import secrets
import sqlite3
from typing import Annotated

from pydantic import Field

from .schema import Obj

StateID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Cursor = Annotated[str, Field(pattern=r"^[0-9a-f]{32}\.[0-9]{1,19}$")]

SCHEMA = """
CREATE TABLE IF NOT EXISTS control (
    id INTEGER PRIMARY KEY CHECK(id=1),
    stream TEXT NOT NULL, state_id TEXT NOT NULL, pristine INTEGER NOT NULL,
    last_valid TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS receipts (
    operation TEXT PRIMARY KEY, action TEXT NOT NULL, revision TEXT NOT NULL,
    started INTEGER NOT NULL, at TEXT NOT NULL, completed INTEGER, outcome TEXT
);
"""

_INITIALIZE = """
INSERT OR IGNORE INTO control(id, stream, state_id, pristine)
SELECT 1, lower(hex(randomblob(16))), lower(hex(randomblob(16))),
    active IS NULL AND epoch=0 AND last_io=0
    AND NOT EXISTS(SELECT 1 FROM events WHERE action='started') FROM slot WHERE id=1;
"""


class Conflict(ValueError):
    """The reviewed deployment has been superseded or the receipt has expired."""


class Ledger:
    """Reads share the caller's SQLite snapshot. Writes share its immediate transaction."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        # Publish the marker and any legacy interruptions in one transaction. A
        # racing opener must neither expose a clean site nor manufacture duplicates.
        if db.execute("SELECT 1 FROM control WHERE id=1").fetchone() is None:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute(_INITIALIZE).rowcount == 1:
                    self._recover_legacy()

    def _recover_legacy(self) -> None:
        """Older sites retained starts and terminal events, but no receipts."""
        # Cycles were serialized. A completion belongs only to the preceding
        # start, even if two attempts used the same revision. Ignore owner events.
        completed: tuple[str, str] | None = None
        rows = self.db.execute(
            "SELECT seq, at, action, revision, CASE WHEN action='started' THEN result END AS data "
            "FROM events WHERE action IN ('started','deploy','run','rollback') ORDER BY seq DESC"
        )
        for row in rows:
            if row["action"] != "started":
                completed = (row["action"], row["revision"])
                continue
            try:
                action = json.loads(row["data"])["operation"]
            except (ValueError, TypeError, KeyError):
                action = None
            if action not in ("deploy", "run", "rollback") or not row["revision"]:
                raise sqlite3.DatabaseError("invalid legacy cycle start")
            if completed != (action, row["revision"]):
                self.record_start(
                    {
                        "operation": action,
                        "operation_id": self.reserve(tracked=False),
                        "revision": row["revision"],
                        "seq": row["seq"],
                        "at": row["at"],
                    }
                )
            completed = None

    def current(self) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM control WHERE id=1").fetchone()

    def rotate(self) -> None:
        self.db.execute("UPDATE control SET state_id=lower(hex(randomblob(16))), pristine=0")

    def acknowledge(self, operation: str, seq: int) -> None:
        """The owner has checked the site. The original outcome is still unknown."""
        self.db.execute(
            "UPDATE receipts SET completed=?, outcome='unknown' "
            "WHERE operation=? AND completed IS NULL",
            (seq, operation),
        )
        self.rotate()

    def receipt(self, operation: str) -> Obj:
        if not re.fullmatch("[0-9a-f]{32}", operation):
            raise ValueError("use the state_id from before the operation")
        item = self.db.execute("SELECT * FROM receipts WHERE operation=?", (operation,)).fetchone()
        if item is None:
            return {"operation": operation, "outcome": "unknown", "reason": "no_receipt"}
        result = dict(item)
        if item["completed"] is None:
            result.update(outcome="unknown", reason="no_confirmed_result")
        elif item["outcome"] == "unknown":
            result.update(
                acknowledged=item["completed"], completed=None, reason="no_confirmed_result"
            )
        return result

    def check(self, action: str, revision: str, if_state: str | None, *, agent: bool) -> Obj | None:
        current = self.current()
        if if_state is None:
            # Older clients can still make their first deployment on a new site.
            if agent and action != "run" and not current["pristine"]:
                raise Conflict("inspect status and pass state_id as if_state before switching")
            return None
        if current["state_id"] == if_state:
            return None
        old = self.receipt(if_state)
        if old.get("action") != action or old.get("revision") != revision:
            raise Conflict("site changed, inspect status and review the difference before retrying")
        # Do not make the previous run's values look like a current reading.
        return {
            "outcome": "recorded" if old["outcome"] != "unknown" else "unknown",
            "receipt": old,
            "next": "read_status",
        }

    def reserve(self, *, tracked: bool) -> str:
        """Allocate one ID for the start and outcome in the caller's transaction."""
        if not tracked:
            # A watcher needs an orphan marker without consuming a reviewed state.
            return secrets.token_hex(16)
        operation: str = self.current()["state_id"]
        self.rotate()
        return operation

    def record_start(self, event: Obj) -> None:
        # On a started event the historical "operation" field names the action.
        self.db.execute(
            "INSERT INTO receipts(operation,action,revision,started,at) VALUES(?,?,?,?,?)",
            (
                event["operation_id"],
                event["operation"],
                event["revision"],
                event["seq"],
                event["at"],
            ),
        )

    def finish(self, operation: str, event: Obj, *, tracked: bool) -> None:
        if not tracked:
            # No receipt was requested. Its completed event remains in history.
            self.db.execute("DELETE FROM receipts WHERE operation=?", (operation,))
            return
        # Discard state read while this cycle was still testing its proposed replacement.
        self.rotate()
        self.db.execute(
            "UPDATE receipts SET completed=?, outcome=? WHERE operation=?",
            (event["seq"], event["outcome"], operation),
        )

    def pending(self, *, revision: str | None = None, exclude: str | None = None) -> Obj | None:
        """Newest unresolved operation. Older sites may have more than one."""
        item = self.db.execute(
            "SELECT operation FROM receipts WHERE completed IS NULL "
            "AND (? IS NULL OR revision=?) AND (? IS NULL OR operation<>?) "
            "ORDER BY started DESC LIMIT 1",
            (revision, revision, exclude, exclude),
        ).fetchone()
        return self.receipt(item["operation"]) if item else None

    def cursor(self, seq: int | None = None) -> str:
        if seq is None:
            seq = self.db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
        return f"{self.current()['stream']}.{seq}"

    def changes(self, after: str, limit: int) -> Obj:
        """Advance only over the page delivered. A gap always needs a new snapshot."""
        if not 1 <= limit <= 50:
            raise ValueError("choose 1 to 50 events")
        if not re.fullmatch(r"[0-9a-f]{32}\.[0-9]{1,19}", after):
            raise ValueError("use the cursor from status or history")
        stream, number = after.split(".")
        seq = int(number)
        oldest, newest = self.db.execute(
            "SELECT COALESCE(MIN(seq),1), COALESCE(MAX(seq),0) FROM events"
        ).fetchone()
        if stream != self.current()["stream"] or not oldest - 1 <= seq <= newest:
            return {"events": [], "gap": True, "next": "read_status"}
        rows = self.db.execute(
            "SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT ?", (seq, limit)
        )
        batch = [{**dict(row), "result": json.loads(row["result"])} for row in rows]
        last = batch[-1]["seq"] if batch else seq
        return {
            "events": batch,
            "gap": False,
            "more": last < newest,
            "cursor": self.cursor(last),
        }

    def remember(self, result: Obj, *, replace: bool) -> None:
        """Last good is per active deployment. It never participates in a program."""
        known: Obj = {} if replace else json.loads(self.current()["last_valid"])
        for name, fact in result.get("facts", {}).items():
            if fact["state"] == "fresh":
                known[name] = {
                    key: fact[key]
                    for key in ("observed", "kind", "simulated", "value", "unit")
                    if key in fact
                }
        self.db.execute("UPDATE control SET last_valid=?", (json.dumps(known),))
