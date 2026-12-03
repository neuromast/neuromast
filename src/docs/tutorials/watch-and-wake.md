# Watch and wake

Arm a rule for the simulated plant button and trace its wake through the ledger.

**Status.** Simulated. Allow a scripted twenty minutes to run the exercise and follow the checkpoints. Use a source checkout with tests and complete the [quickstart](../quickstart.md). The script uses a controlled clock and an owner-registered polling route from the gateway test fixture.

From `src/`, run `uv run python -m docs._snippets.watch_and_wake`. It stops on a failed checkpoint and removes its temporary state on exit.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wake-path-dark.svg">
  <img src="../figures/wake-path-light.svg" alt="A wake needs an eligible route with budget; a storm leaves one summary: a decision flow from a fired rule, where an ineligible or non-urgent event stays in the ledger, a spent budget collapses firings into one stored summary with counts, and only an eligible route with budget reserves and sends a wake note." width="720">
</picture>

The gateway reserves a wake from the owner's route allowance. Later rule firings collapse into a summary when the allowance is spent. The exercise simulates the first outcome: one firing reserves one wake. For the spent allowance, the [soil-watch client](first-pico.md#watch-a-soil-reading) records one wake and one collapsed firing, and `tests/gateway/test_attention.py::test_a_storm_gives_the_allowance_and_then_one_summary` checks that a simulated storm gives the allowed wakes and then one summary with its counts.

## Propose what to watch

Read the script while you follow the output. The objective asks to be told when the plant button is pressed. The rule binds the measured button to its producer and compares its value to `true`. The fixture uses scripted timing floors so a button press can fire immediately.

<!-- include: docs/_snippets/watch_and_wake.py -->
```python
"""Watch the simulated plant's button using an owner-registered test route."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from tests.gateway.rig import AGENT, BUTTON, Rig, record, regrant

ROUTE = "route:claude-code"


def watch(rig: Rig) -> None:
    # Lower the timing floors for the simulated clock. Keep the fixture's wake allowance.
    rig.service.put_grant(
        regrant(record("grant.json"), min_hold_ms=0, min_cooldown_ms=0, min_blanking_ms=0)
    )
    gateway = rig.gateway
    rig.port.plant.button = False
    gateway.tick()
    before: Any = gateway.observe(AGENT, {"mode": "snapshot"})

    objective = record("objective-propose-call.json")["objective"] | {
        "words": "Tell me when the plant button is pressed.",
        "sources": [BUTTON],
        "rules": ["rule:button"],
    }
    rule = {
        "id": "rule:button",
        "objective": objective["id"],
        "author": AGENT,
        "label": "Plant button pressed",
        "inputs": [
            {"id": "b", "ref": BUTTON, "kind": "measured", "producer": BUTTON, "max_age_ms": 2000}
        ],
        "condition": {"input": "b", "op": "eq", "value": True},
        "hold_ms": 0,
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": "2027-01-01T00:00:00Z",
    }
    proposed: Any = gateway.objective(
        AGENT, {"action": "propose", "objective": objective, "rules": [rule]}
    )
    assert proposed["objective"]["state"] == "proposed", proposed
    print("proposed:", proposed["objective"]["id"], rule["id"])

    replay: Any = gateway.objective(AGENT, {"action": "test", "id": rule["id"]})
    assert replay["replay"]["passed"] and replay["replay"]["arm_mode"] == "grant", replay
    print("replayed: passed, arm by grant")

    armed = gateway.objective(
        AGENT, {"action": "arm", "id": rule["id"], "digest": replay["digest"]}
    )
    active = gateway.objective(
        AGENT,
        {"action": "arm", "id": objective["id"], "digest": proposed["objective"]["digest"]},
    )
    assert armed["state"] == "armed" and active["state"] == "active"
    print("armed: rule armed, objective active")

    rig.port.plant.button = True
    rig.advance(1000)
    (note,) = gateway.tick()
    assert note["kind"] == "wake" and note["rule"] == rule["id"]
    print("note:", note["kind"], note["rule"])

    polled: Any = gateway.notes(AGENT, before["cursor"])
    assert [item["id"] for item in polled["notes"]] == [note["id"]]
    log: Any = gateway.observe(
        AGENT, {"mode": "log", "cursor": before["cursor"], "kinds": ["retrieval", "run"]}
    )
    assert [entry["kind"] for entry in log["entries"]] == ["retrieval"]
    wakes = gateway.attention.wakes_today(ROUTE)
    assert wakes == 1
    print("ledger: wakes spent", wakes, "| retrieval recorded | no run recorded")


if __name__ == "__main__":
    with TemporaryDirectory() as home:
        rig = Rig(Path(home))
        try:
            watch(rig)
        finally:
            rig.close()
```

## Replay and arm

Find `replayed: passed, arm by grant` in the output. Replay checks the rule against recorded input. The script uses the replayed rule digest to arm the rule. It then activates the objective with its own digest. A failed replay stops the script before either is armed.

## See the note and read the ledger

The simulated button changes after the rule arms. The gateway reserves a wake and records a note. The fixture polls from the saved cursor and reads the retrieval log. Find each checkpoint in this simulated output.

<!-- include: docs/_snippets/watch_and_wake.txt -->
```text
proposed: obj:basil rule:button
replayed: passed, arm by grant
armed: rule armed, objective active
note: wake rule:button
ledger: wakes spent 1 | retrieval recorded | no run recorded
```

The ledger shows that a wake was spent and the note was fetched. No host run was recorded. The test calls the same gateway operations that back `nm_objective` and `nm_observe`. The default MCP simulator has no registered wake route. Try its summary-rule workflow next. [Watch a plant](../guides/watch-a-plant.md) · [Attention and wakes](../concepts/attention-and-wakes.md)

[Docs home](../index.md) · [All pages](../llms.txt)
