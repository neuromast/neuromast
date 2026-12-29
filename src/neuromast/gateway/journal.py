"""The journal: an append-only, hash-linked, signed SQLite log every record is projected from."""

import hashlib
import hmac
import json
import os
import sqlite3
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from ..contract.canonical import Json, canonical_json, digest
from .times import Clock

GENESIS = digest(b"nm05 journal")
Record = tuple[str, str | None, Mapping[str, object]]

UNVERIFIED = "Journal verification failed. Preserve the journal and have the owner check its key."
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS journal (
    rev INTEGER PRIMARY KEY, at INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT,
    body TEXT NOT NULL, prev TEXT NOT NULL, sig TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS journal_kind_key ON journal (kind, key);
CREATE INDEX IF NOT EXISTS journal_note_rev ON journal (kind, rev) WHERE kind = 'note';
CREATE TRIGGER IF NOT EXISTS journal_no_update BEFORE UPDATE ON journal
    BEGIN SELECT RAISE(ABORT, 'the journal is append-only'); END;
CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journal
    WHEN OLD.rev >= (SELECT CAST(value AS INTEGER) FROM meta WHERE name = 'floor')
    BEGIN SELECT RAISE(ABORT, 'the journal is append-only above its floor'); END;
"""


@dataclass(frozen=True)
class Entry:
    """One committed entry; `rev` is the journal revision that facts and cursors name."""

    rev: int
    at: int
    kind: str
    key: str | None
    body: dict[str, Any]
    prev: str
    sig: str

    @property
    def digest(self) -> str:
        """The hash the next entry links to."""
        return _entry_digest(self.rev, self.at, self.kind, self.key, self.body, self.prev)


class Journal:
    """Appends entries in order; nothing is updated, and only retention removes old ones."""

    def __init__(self, path: Path | str, key: bytes, clock: Clock) -> None:
        if not key:
            raise ValueError("the journal key is empty; an empty key signs nothing")
        if str(path) != ":memory:":
            # Facts, notes, outcomes and rules are projected from this file: keep it owner-only.
            fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDONLY, 0o600)
            try:
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        self._db = sqlite3.connect(str(path), isolation_level=None)
        self._key = key
        self.clock = clock
        self.quarantined = False
        self.retained_only = False
        self._version: int | None = None
        try:
            tables = {
                name
                for (name,) in self._db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if tables and not {"meta", "journal"} <= tables:
                self.quarantined = True
                return
            self._db.executescript(_SCHEMA)
            if not tables:  # never silently replace missing retention metadata on an old file
                self._db.execute(
                    "INSERT OR IGNORE INTO meta VALUES ('floor', '1'), ('floor_prev', ?)",
                    (GENESIS,),
                )
        except sqlite3.DatabaseError:
            # The gateway can still send an authorized device stop without using storage.
            self.quarantined = True

    def close(self) -> None:
        """Close the database; later appends raise `sqlite3.ProgrammingError`."""
        self._db.close()

    def append(self, kind: str, body: Mapping[str, object], key: str | None = None) -> Entry:
        """Commit one entry, linked to the last and signed, and return it."""
        return self.append_many([(kind, key, body)])[0]

    def append_many(self, records: Sequence[Record]) -> list[Entry]:
        """Commit related records together, or leave the journal unchanged."""
        if not records:
            return []
        made: list[Entry] = []
        with self.transaction():
            if not self.check():
                raise sqlite3.IntegrityError(UNVERIFIED)
            last = self._row("SELECT * FROM journal ORDER BY rev DESC LIMIT 1", ())
            rev = last.rev + 1 if last else self.floor()
            prev = last.digest if last else self._meta("floor_prev")
            for kind, key, body in records:
                plain = cast(dict[str, Any], json.loads(json.dumps(body)))
                at = self.clock()
                entry_hash = _entry_digest(rev, at, kind, key, plain, prev)
                sig = self._sign(entry_hash)
                self._db.execute(
                    "INSERT INTO journal VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (rev, at, kind, key, json.dumps(plain, sort_keys=True), prev, sig),
                )
                made.append(Entry(rev, at, kind, key, plain, prev, sig))
                rev += 1
                prev = entry_hash
        return made

    @contextmanager
    def transaction(self) -> Generator[None]:
        """Group related entries, with nested batches rolling back together on failure."""
        if self.quarantined:
            raise sqlite3.IntegrityError(UNVERIFIED)
        if self._db.in_transaction:
            self._db.execute("SAVEPOINT journal_batch")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK TO journal_batch")
                raise
            finally:
                self._db.execute("RELEASE journal_batch")
            return
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def head(self) -> int:
        """The last committed revision, or one below the floor when nothing is retained."""
        row = self._db.execute("SELECT MAX(rev) FROM journal").fetchone()
        return int(row[0]) if row[0] is not None else self.floor() - 1

    def floor(self) -> int:
        """The oldest revision retention has kept."""
        return int(self._meta("floor"))

    def entries(
        self,
        after: int = 0,
        upto: int | None = None,
        kinds: Sequence[str] = (),
        key: str | None = None,
    ) -> list[Entry]:
        """Entries with `after < rev <= upto`, of the given kinds and key, in order."""
        sql = "SELECT * FROM journal WHERE rev > ? AND rev <= ?"
        params: list[object] = [after, self.head() if upto is None else upto]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            params += kinds
        if key is not None:
            sql += " AND key = ?"
            params.append(key)
        return [_entry(row) for row in self._db.execute(sql + " ORDER BY rev", params)]

    @contextmanager
    def note_entries(self, after: int, upto: int) -> Generator[Iterator[Entry]]:
        """Read notes in revision order and release the cursor even on an early page boundary."""
        sql = "SELECT * FROM journal WHERE kind = 'note' AND rev > ? AND rev <= ? ORDER BY rev"
        with closing(self._db.execute(sql, (after, upto))) as rows:
            yield map(_entry, rows)

    def last(self, kind: str, key: str) -> Entry | None:
        """The latest entry of one kind and key."""
        return self._row(
            "SELECT * FROM journal WHERE kind = ? AND key = ? ORDER BY rev DESC LIMIT 1",
            (kind, key),
        )

    def count(self, kind: str, key: str | None = None, since_ms: int = 0) -> int:
        """How many entries of one kind, and key, were committed at or after `since_ms`."""
        sql = "SELECT COUNT(*) FROM journal WHERE kind = ? AND at >= ?"
        params: list[object] = [kind, since_ms]
        if key is not None:
            sql += " AND key = ?"
            params.append(key)
        return int(self._db.execute(sql, params).fetchone()[0])

    def _data_version(self) -> int:
        """SQLite changes this connection's value when *another* connection commits."""
        return int(self._db.execute("PRAGMA data_version").fetchone()[0])

    def check(self, *, force: bool = False) -> bool:
        """Verify on each gateway start and after external commits. A failure stays latched."""
        if not self.quarantined:
            try:
                if force or self._version != self._data_version():
                    self.quarantined = not self.verify()
            except sqlite3.Error:
                self.quarantined = True
        return not self.quarantined

    def verify(self) -> bool:
        """Check the actual retained sequence, including the floor, in a single snapshot."""
        try:
            with self.transaction():
                floor = self.floor()
                prev = self._meta("floor_prev")
                if floor < 1 or str(floor) != self._meta("floor"):
                    return False
                if floor == 1 and prev != GENESIS:
                    return False
                stamp = self._db.execute(
                    "SELECT value FROM meta WHERE name = 'observations_pruned'"
                ).fetchone()
                expected = floor
                # Start at the actual first row. Filtering by the declared floor could
                # silently skip altered entries or verify an empty range past the head.
                for row in self._db.execute("SELECT * FROM journal ORDER BY rev"):
                    entry = _entry(row)
                    if entry.rev != expected or entry.prev != prev:
                        return False
                    prev = entry.digest
                    if not hmac.compare_digest(entry.sig, self._sign(prev)):
                        return False
                    if (
                        entry.rev == floor
                        and stamp is not None
                        and not hmac.compare_digest(stamp[0], self._checkpoint(entry))
                    ):
                        return False
                    expected += 1
                if (floor > 1 and expected == floor) or (floor == 1 and stamp is not None):
                    return False
                self.retained_only = floor > 1 and stamp is None
                self._version = self._data_version()
                return True
        except (sqlite3.Error, ValueError, TypeError, IndexError, OverflowError, RecursionError):
            return False

    def _checkpoint(self, first: Entry) -> str:
        """Bind a verified observation-only cut to this exact first retained entry."""
        payload = {"nm05_observations_pruned": first.rev, "first": first.digest}
        return self._sign(digest(canonical_json(cast(Json, payload))))

    def prune(self, below: int) -> None:
        """Keep command evidence. Only an observation-only prefix preserves effect authority."""
        with self.transaction():
            if not self.check(force=True):
                raise sqlite3.IntegrityError(UNVERIFIED)
            kept = self._row("SELECT * FROM journal WHERE rev = ?", (below,))
            if kept is None or below <= self.floor():
                return
            removed = {
                kind
                for (kind,) in self._db.execute(
                    "SELECT DISTINCT kind FROM journal WHERE rev < ?", (below,)
                )
            }
            if removed.intersection({"command", "renewal", "routine_run", "outcome", "receipt"}):
                raise ValueError("retention would discard command or routine evidence")
            # An older cut with no proof cannot become trusted just by pruning it again.
            # Losing a status timer only delays the next observation summary. It carries
            # no permission, reservation or effect evidence. Notes themselves stay protected.
            proven = not self.retained_only and removed <= {"fact", "gap", "status_clock"}
            self._db.execute("UPDATE meta SET value = ? WHERE name = 'floor'", (str(below),))
            self._db.execute("UPDATE meta SET value = ? WHERE name = 'floor_prev'", (kept.prev,))
            self._db.execute("DELETE FROM meta WHERE name = 'observations_pruned'")
            if proven:
                self._db.execute(
                    "INSERT INTO meta VALUES ('observations_pruned', ?)", (self._checkpoint(kept),)
                )
            self._db.execute("DELETE FROM journal WHERE rev < ?", (below,))
        self.retained_only = not proven
        self._version = None  # check the committed cut, even if an outer transaction rolls back

    def _sign(self, entry_digest: str) -> str:
        return hmac.new(self._key, entry_digest.encode(), hashlib.sha256).hexdigest()

    def _meta(self, name: str) -> str:
        return str(self._db.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()[0])

    def _row(self, sql: str, params: tuple[object, ...]) -> Entry | None:
        row = self._db.execute(sql, params).fetchone()
        return _entry(row) if row else None


def _entry_digest(rev: int, at: int, kind: str, key: str | None, body: object, prev: str) -> str:
    whole = {"rev": rev, "at": at, "kind": kind, "key": key, "body": body, "prev": prev}
    return digest(canonical_json(cast(Json, whole)))


def _entry(row: tuple[Any, ...]) -> Entry:
    rev, at, kind, key, body, prev, sig = row
    decoded: object = json.loads(body)
    if not isinstance(decoded, dict):
        raise ValueError("a journal record must be an object")
    return Entry(rev, at, kind, key, cast(dict[str, Any], decoded), prev, sig)
