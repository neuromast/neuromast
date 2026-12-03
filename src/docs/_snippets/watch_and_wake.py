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
