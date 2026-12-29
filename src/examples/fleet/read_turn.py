"""Example owner runner for a read-only simulated station beside this file.

Install a copy with an absolute Python shebang as shown by rehearse_turn.py.
Only the wake ID and a controlled status reach the local record. A host that
uses a model must also verify that the corresponding turn completed.
"""

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from neuromast import Client, Options
from neuromast.agent.inbox import FleetWake
from neuromast.fleet.schema import decode

ROOT = Path(__file__).resolve().parent


async def read(wake: FleetWake) -> str:
    command = [
        sys.executable,
        "-I",
        "-m",
        "neuromast.cli",
        "fleet",
        "--home",
        str(ROOT / "site"),
        "serve",
    ]
    async with Client(Options(server=command, timeout_s=60)) as client:
        inventory = await client.fleet("inventory")
        status = await client.fleet("status")
    if inventory["access"] != "read":
        raise ValueError("expected a read-only profile")
    if status["health"] != "healthy" or status["active"] != wake.current.active:
        return "recheck"
    sample = status.get("last")
    facts = sample.get("facts") if isinstance(sample, Mapping) else None
    advice = facts.get("advice") if isinstance(facts, Mapping) else None
    if not isinstance(advice, Mapping) or advice.get("state") != "fresh":
        return "recheck"
    if advice.get("simulated") is True and advice.get("value") == "inspect_pot":
        return "inspect"
    return "recheck"


def main() -> None:
    wake = FleetWake.model_validate(decode(sys.stdin.buffer.read(8193)))
    outcome = asyncio.run(read(wake))
    # The caller created an owner-only directory. Refuse to overwrite another run.
    with (ROOT / wake.id).open("x") as record:
        record.write(outcome + "\n")
        record.flush()
        os.fsync(record.fileno())
    print(json.dumps({"completed": wake.id}))


if __name__ == "__main__":
    main()
