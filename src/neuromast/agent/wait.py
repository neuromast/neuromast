"""Hold one connection between checks. Do not run a cycle or infer an action from a note."""

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .inbox import Checkpoint, FleetWake, Inbox, Signal, dispatch, identity

if TYPE_CHECKING:
    from neuromast.client import Options

Obj = dict[str, Any]


def fleet_state(
    source: str, previous: Checkpoint | None, status: Obj, step: str | None
) -> Checkpoint:
    """Coalesce regular sensor cycles. Report loss of confidence as a transition."""
    condition = None
    if step:
        fact = status.get("last", {}).get("facts", {}).get(step, {})
        if fact.get("state") == "fresh" and type(fact.get("value")) is bool:
            condition = "true" if fact["value"] else "false"
        else:
            condition = "unknown"
    current = Signal(
        health=status["health"],
        watching=status["watching"],
        active=status["active"],
        condition=condition,
    )
    alert = current.health not in ("idle", "healthy") or condition in ("true", "unknown")
    if previous:
        alert = previous.signal != current
    wake = FleetWake(id=uuid4().hex, current=current) if alert else None
    return Checkpoint(source=source, signal=current, pending=wake)


def wait_fleet(
    inbox: Inbox,
    home: Path,
    step: str | None,
    once: bool,
    receiver: list[str] | None,
    interval: int = 2,
) -> Obj:
    if step is not None and not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", step):
        raise ValueError("choose a named boolean step")
    source = identity("fleet", str(home.resolve()), step)
    inbox.bind(source)
    delay = interval * 1000
    if inbox.pending:
        return dispatch(inbox, receiver, delay)

    from neuromast.fleet import Fleet

    if not (home / "site.json").is_file() and not (home / "fleet.sqlite").is_file():
        raise ValueError("choose an existing fleet home")
    with Fleet(home) as fleet:
        view: str | None = None
        while True:
            status = fleet.status(view)
            if not status.get("unchanged"):
                state = fleet_state(source, inbox.saved, status, step)
                inbox.save(state)
                view = status["view"]
            if once or inbox.pending:
                return dispatch(inbox, receiver, delay)
            time.sleep(interval)


async def wait_notes(
    inbox: Inbox, options: "Options", once: bool, receiver: list[str] | None
) -> Obj:
    import asyncio

    from neuromast.client import Client

    if options.url is not None:
        try:
            source = identity("gateway", options.endpoint(), options.token)
        except ValueError:
            raise ValueError("use a loopback HTTP gateway with a separate token file") from None
    elif options.home is not None:
        source = identity("simulation", str(options.home.resolve()))
    else:
        raise ValueError("choose a simulator directory or loopback gateway")
    inbox.bind(source)
    delay = 10_000
    if not inbox.pending:
        try:
            async with Client(options) as client:
                while True:
                    after = inbox.saved.cursor if inbox.saved else None
                    page = await client.poll_notes(after)
                    inbox.save(page.checkpoint(source, after))
                    delay = page.nextPollMs if page.hasMore else max(1000, page.nextPollMs)
                    if once or inbox.pending:
                        break
                    await asyncio.sleep(delay / 1000)
        except Exception:
            # Protocol and connection errors may include account, path or note contents.
            raise ValueError(
                "wake check interrupted, inspect pending and retry this source"
            ) from None
    return dispatch(inbox, receiver, delay)
