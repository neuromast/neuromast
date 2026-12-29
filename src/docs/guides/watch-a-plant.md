# Watch a plant

Propose, replay-test and arm an objective and a notify rule, so the gateway watches for you.

**Status.** Simulated. This example uses the `watch` scope on the simulator's act grant. The example uses `act=True` to obtain that scope. The notification rule names no output.

## Read what you may watch

Call `nm_describe` first for each thing, its refs and your scopes. Pass `what` `grant` for your attention limits, such as the shortest hold and cooldown a rule may use.

## Propose, test and arm

From `src/`, run `uv run python examples/stories/watch-a-plant/client.py` after installing the locked dependencies. The story uses a temporary simulator home.

The simulated rule holds above a scripted raw count of 26100 for a scripted 30 minutes. The raw count has no unit. For an owner-reviewed installation, choose a threshold from that pot's readings.

<!-- include: examples/stories/watch-a-plant/client.py -->
```python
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
```

The number of samples depends on how often the simulator reads during setup. The example checks for at least one sample and no rule firings.

<!-- include: examples/stories/watch-a-plant/output.txt -->
```text
proposed: obj:basil rule:basil-dry
replay: at least one sample, 0 fired
rule: armed objective: active
```

1. **Propose.** Send the objective and its rules together. The gateway assigns each a revision and a digest, and keeps both as proposed.
2. **Test.** Replay the rule with `replay_since`, an ISO 8601 duration. The reply says whether it passed, how often it would have fired, and its `arm_mode`.
3. **Arm.** Arm the rule with the digest from `test`, then arm the objective with its digest. Editing a rule changes its digest and needs a new test.

`arm_mode` `grant` means your grant lets you arm the rule. `arm_mode` `console` means the owner must approve it at the console; tell them.

Each rule input names its `producer`. The rule reads facts only from that producer, live and in replay.

## Choose a notification level

- A **summary** rule adds a line to a periodic summary. It arms in the simulator.
- A **wake** rule wakes the agent through a route the owner registered. The simulator registers no route, so arming a wake rule there is refused with `field` `route`.

Durations such as `hold_ms` and `cooldown_ms` are in milliseconds and must meet your grant's floors. After a refusal, change the field it names, or read your limits with `nm_describe` and `what` `grant`.

## Read changes and notes

Save the cursor from `nm_observe` with `mode` `snapshot`. Pass it to `nm_observe` with `mode` `changes` for the facts, notes and receipts since. You see only the notes and entries your routes and subjects allow. If `gap` is `true`, retention cut the range: take a new snapshot.

To trace a wake on a registered simulated route, follow the [watch and wake tutorial](../tutorials/watch-and-wake.md).

[All pages](../llms.txt)
