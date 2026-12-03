"""The journal: an append-only, hash-linked, signed SQLite log every record is projected from."""

import hashlib
import hmac
import json
import os
import sqlite3
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from ..contract.canonical import Json, canonical_json, digest
from .times import Clock

GENESIS = digest(b"nm05 journal")
Record = tuple[str, str | None, Mapping[str, object]]

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO meta VALUES ('floor', '1'), ('floor_prev', '{GENESIS}');
CREATE TABLE IF NOT EXISTS journal (
    rev INTEGER PRIMARY KEY, at INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT,
    body TEXT NOT NULL, prev TEXT NOT NULL, sig TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS journal_kind_key ON journal (kind, key);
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
        self._db.executescript(_SCHEMA)
        self._key = key
        self.clock = clock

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

    def verify(self) -> bool:
        """Check every retained entry's link and signature."""
        prev = self._meta("floor_prev")
        for entry in self.entries(self.floor() - 1):
            if entry.prev != prev or not hmac.compare_digest(entry.sig, self._sign(entry.digest)):
                return False
            prev = entry.digest
        return True

    def prune(self, below: int) -> None:
        """Retention: drop entries under `below`, keeping the hash the first kept one links to."""
        kept = self.entries(below - 1, below)
        if not kept or below <= self.floor():
            return
        self._db.execute("BEGIN IMMEDIATE")
        self._db.execute("UPDATE meta SET value = ? WHERE name = 'floor'", (str(below),))
        self._db.execute("UPDATE meta SET value = ? WHERE name = 'floor_prev'", (kept[0].prev,))
        self._db.execute("DELETE FROM journal WHERE rev < ?", (below,))
        self._db.execute("COMMIT")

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
    return Entry(rev, at, kind, key, json.loads(body), prev, sig)
