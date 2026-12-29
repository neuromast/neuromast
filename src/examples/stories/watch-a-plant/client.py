"""Propose an objective and a rule that notifies, replay the rule over history, then arm both."""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio

from neuromast import Client, Options

AGENT = "agent:claude-code-1"  # the principal of the simulator's act grant


def expires(days: int) -> str:
    """A fresh private simulation must work after a calendar year changes."""
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def objective(soil: str) -> dict[str, Any]:
    """What to watch, in the owner's words."""
    return {
        "id": "obj:basil",
        "author": AGENT,
        "words": "Tell me when the basil is drying out.",
        "subjects": ["basil"],
        "sources": [soil],
        "maintain": [],
        "rules": ["rule:basil-dry"],
        "tell": {"default": "summary", "route": "route:claude-code"},
        "expires": expires(2),
    }


def rule(soil: str) -> dict[str, Any]:
    """Dry means a raw count above 26100 for 30 minutes (both simulated values, not calibrated);
    it adds a line to the summary."""
    return {
        "id": "rule:basil-dry",
        "objective": "obj:basil",
        "author": AGENT,
        "label": "Basil is drying out",
        "inputs": [
            {
                "id": "s",
                "ref": soil,
                "kind": "measured",
                "producer": soil,
                "max_age_ms": 180000,
                "attest": "vouched",
            }
        ],
        "condition": {"id": "dry", "input": "s", "op": "gt", "value": 26100},
        "hold_ms": 1800000,
        "rearm": {"after_clear_ms": 3600000},
        "cooldown_ms": 21600000,
        "effect": {"tell": {"level": "summary", "route": "route:claude-code", "evidence": "none"}},
        "expires": expires(1),
    }


async def main(home: Path) -> None:
    async with Client(Options(home=home, act=True)) as client:
        card: Any = await client.describe()
        soil = f"{card['things'][0]['id']}/soil_raw"

        proposed: Any = await client.call(
            "nm_objective",
            {"action": "propose", "objective": objective(soil), "rules": [rule(soil)]},
        )
        assert proposed["objective"]["state"] == "proposed"
        print("proposed:", proposed["objective"]["id"], proposed["rules"][0]["id"])

        tested: Any = await client.call(
            "nm_objective", {"action": "test", "id": "rule:basil-dry", "replay_since": "PT1H"}
        )
        replay = tested["replay"]
        assert replay["passed"] and replay["arm_mode"] == "grant"
        # Periodic reads can arrive during setup. Require evidence whatever the host speed.
        assert replay["samples"] >= 1 and replay["fired"] == 0
        print("replay: at least one sample, 0 fired")

        armed: Any = await client.call(
            "nm_objective", {"action": "arm", "id": "rule:basil-dry", "digest": tested["digest"]}
        )
        assert armed["state"] == "armed"
        active: Any = await client.call(
            "nm_objective",
            {"action": "arm", "id": "obj:basil", "digest": proposed["objective"]["digest"]},
        )
        assert active["state"] == "active"
        print("rule:", armed["state"], "objective:", active["state"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder) / "sim")
