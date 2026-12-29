"""An opt-in owner runner reports a finished turn, distinct from queue acceptance."""

import json
from collections.abc import Callable
from time import sleep
from typing import Any

from neuromast.fleet.process import exchange
from neuromast.fleet.schema import decode

from .inbox import Inbox, checked_program


def _attempt(inbox: Inbox, runner: list[str], timeout: int) -> dict[str, Any]:
    wake = inbox.pending
    if not wake:
        raise ValueError("no outstanding delivery")
    program = checked_program(runner)
    payload = wake.model_dump_json().encode() + b"\n"
    # A new process can inspect this attempt even if we die before reading stdout.
    # Replaying a queued notification is allowed. Repeating an uncertain turn is not.
    inbox.begin(runner[1])
    try:
        reply = decode(exchange([program], payload, timeout=timeout))
        if reply != {"completed": wake.id}:
            raise ValueError("wrong completion")
        turn = inbox.finish(wake.id, "completed")
    except (OSError, ValueError):
        raise ValueError(
            "turn completion uncertain, check agent receipt before proceeding"
        ) from None
    return {"receipt": turn.model_dump()}


def serve(
    inbox: Inbox,
    poll: Callable[[], dict[str, Any]],
    runner: list[str],
    *,
    timeout: int,
    turns: int,
    cooldown: int,
    once: bool,
) -> dict[str, Any]:
    """Keep the same consumer lock from initial baseline to the final receipt."""
    if not 1 <= turns <= 64 or (once and turns != 1):
        raise ValueError("choose 1 to 64 turns, or one with --once")
    if not 1 <= timeout <= 900 or not 1 <= cooldown <= 3600:
        raise ValueError("choose --timeout from 1 to 900 and --cooldown from 1 to 3600 seconds")
    inbox.for_turns()
    checked_program(runner)
    remaining = turns
    while True:
        item = poll()
        if not inbox.pending:
            return {"receipt": None, "next_poll_ms": item["next_poll_ms"]}
        result = _attempt(inbox, runner, timeout)
        result["next_poll_ms"] = max(cooldown * 1000, item["next_poll_ms"])
        remaining -= 1
        if not remaining:
            return result
        print(json.dumps(result, separators=(",", ":")), flush=True)
        sleep(result["next_poll_ms"] / 1000)
