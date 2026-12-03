"""Recover local bookcase notes by cursor and prepare the separate morning read."""

import argparse
import json
import os
import sqlite3
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from neuromast.contract.canonical import Json
from neuromast.wiring import read_token

from .watch import (
    GAP_RULE,
    LAMP,
    MESSAGES,
    MORNING,
    MORNING_RULE,
    MORNING_SNAPSHOT,
    PROBE_RULE,
    SCORE,
    SEQUENCE_GAPS,
    UK,
)

Record = dict[str, Json]
Read = Callable[[Record], Awaitable[Record]]
_START = "1970-01-01T00:00:00Z"


def _records(value: Json) -> list[Record]:
    return [dict(cast(Mapping[str, Json], row)) for row in cast(list[Json], value)]


def _present(note: Record) -> Record:
    message = MESSAGES.get(str(note.get("rule")))
    return note | ({"message": message} if message is not None else {})


class Inbox:
    """A reader's own SQLite cursor and inbox. Accept a note and advance together."""

    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cursor (slot INTEGER PRIMARY KEY CHECK (slot=1), value TEXT);
            CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, note TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS morning (day TEXT PRIMARY KEY, summary TEXT NOT NULL);
        """)

    def close(self) -> None:
        self.db.close()

    def cursor(self) -> str | None:
        row = self.db.execute("SELECT value FROM cursor WHERE slot=1").fetchone()
        return str(row[0]) if row is not None else None

    def history(self) -> list[Record]:
        """Recover committed notes even if the terminal was closed after polling."""
        return [
            json.loads(row[0]) for row in self.db.execute("SELECT note FROM inbox ORDER BY rowid")
        ]

    async def poll(self, read: Read) -> Record:
        """Read from a saved cursor. On retention gaps, replay what remains and report the gap."""
        before = self.cursor()
        start = {"cursor": before} if before is not None else {"since": _START}
        page = await read({"mode": "changes", **start})
        gap = page.get("gap") is True
        if gap:
            page = await read({"mode": "changes", "since": _START})
        cursor = cast(str, page["cursor"])
        if before is not None and int(cursor.removeprefix("j")) < int(before.removeprefix("j")):
            raise ValueError("gateway journal moved backwards; use the correct journal and inbox")
        saved: list[Record] = []
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.cursor() != before:
                return {"cursor": self.cursor(), "notes": [], "gap": False}
            for note in _records(page["notes"]):
                item = _present(note)
                inserted = self.db.execute(
                    "INSERT OR IGNORE INTO inbox VALUES (?, ?)", (item["id"], json.dumps(item))
                )
                if inserted.rowcount:
                    saved.append(item)
            self.db.execute("INSERT OR REPLACE INTO cursor VALUES (1, ?)", (cursor,))
        return {"cursor": cursor, "notes": saved, "gap": gap}

    async def morning(self, read: Read, now: datetime) -> Record | None:
        """Retrieve the gateway's one scheduled occurrence for this date."""
        local = now.astimezone(UK)
        day = local.date()
        if local.time() < MORNING:
            return None
        if self.db.execute("SELECT 1 FROM morning WHERE day=?", (str(day),)).fetchone():
            return None
        since = datetime.combine(day - timedelta(days=1), MORNING, UK)
        page = await read({"mode": "changes", "since": since.isoformat()})
        notes = _records(page["notes"])
        scheduled = next(
            (
                note
                for note in notes
                if note.get("id") == f"occ:bookcase-morning-{day}"
                and note.get("rule") == MORNING_RULE
            ),
            None,
        )
        if scheduled is None:
            return None
        report = morning_report(day, scheduled, notes)
        with self.db:
            inserted = self.db.execute(
                "INSERT OR IGNORE INTO morning VALUES (?, ?)", (str(day), json.dumps(report))
            )
        return report if inserted.rowcount else None


def morning_report(day: date, scheduled: Record, notes: list[Record]) -> Record:
    """Read the frozen shelf evidence and the gaps preceding the scheduled occurrence."""
    revision = cast(int, scheduled["journal_rev"])
    gaps = [
        _present(note)
        for note in notes
        if note.get("rule") in {GAP_RULE, PROBE_RULE} and cast(int, note["journal_rev"]) < revision
    ]
    facts: list[Record] = []
    for glimpse in _records(scheduled.get("facts", [])):
        if glimpse["fact"] == MORNING_SNAPSHOT:
            facts.extend(_records(glimpse["value"]))
        elif glimpse["fact"] == SEQUENCE_GAPS:
            gaps.extend(_records(glimpse["value"]))
        elif glimpse["fact"] != SCORE:
            # Older glimpses had no observation times to identify yesterday's score.
            facts.append(glimpse)
    scores = [fact for fact in facts if fact["fact"] == SCORE]
    lamp = [fact for fact in facts if fact["fact"] == LAMP]
    gaps.sort(key=lambda gap: cast(int, gap["journal_rev"]))
    return {
        "day": str(day),
        "score_day": str(day - timedelta(days=1)),
        "schedule": "08:30 Europe/London",
        "cursor": scheduled["cursor"],
        "occurrence": scheduled["id"],
        "observed": scheduled["at"],
        "gaps": gaps,
        "sensors": [fact for fact in facts if fact["fact"] not in {LAMP, SCORE}],
        "yesterday_scored_crossing": scores or None,
        "lamp_state": lamp or None,
    }


async def _read_local(args: argparse.Namespace, inbox: Inbox) -> Json:
    url = str(args.url)
    target = urlsplit(url)
    if (
        target.scheme != "http"
        or target.hostname not in {"127.0.0.1", "::1"}
        or target.username
        or target.password
        or target.path != "/mcp"
        or target.query
        or target.fragment
    ):
        raise ValueError("use the bookcase gateway's numeric loopback /mcp URL")
    token = read_token(args.token_file)
    async with (
        httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            trust_env=False,
            timeout=15,
        ) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):

        async def observe(parameters: Record) -> Record:
            response = await client.call_tool("nm_observe", parameters)
            if response.is_error or response.structured_content is None:
                raise ValueError("the gateway refused the bookcase observation")
            return cast(Record, response.structured_content)

        if args.command == "morning":
            return await inbox.morning(observe, datetime.now(UK))
        return await inbox.poll(observe)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbox", type=Path, required=True, help="private database for one reader")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("poll", "morning"):
        command = commands.add_parser(name)
        command.add_argument("--url", default="http://127.0.0.1:8765/mcp")
        command.add_argument("--token-file", type=Path, required=True)
    commands.add_parser("inbox")
    args = parser.parse_args()
    os.umask(0o077)
    inbox = Inbox(args.inbox)
    try:
        result = inbox.history() if args.command == "inbox" else anyio.run(_read_local, args, inbox)
        if result is not None:
            print(json.dumps(result, indent=2))
    finally:
        inbox.close()


if __name__ == "__main__":
    main()
