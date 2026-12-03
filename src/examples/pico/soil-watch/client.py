"""Replay a measured-input rule, arm it and observe the scripted unplug."""

import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp_types import Request
from pydantic import BaseModel, ConfigDict

from examples.pico.lab import AGENT, OPEN_MAX, ROUTE, call, connect
from firmware.pico.boards import SOIL_PIN

PROFILE = "picobricks-read-reduced"
RULE = "rule:soil-dry"
OBJECTIVE = "obj:soil"
EXPIRES = "2026-11-23T00:00:00Z"


class NotePoll(Request[dict[str, Any], str]):
    """Poll the server's draft MCP event extension."""


class NotePage(BaseModel):
    model_config = ConfigDict(extra="allow")
    cursor: str
    events: list[dict[str, Any]]


async def notes(client: Client, cursor: str | None = None) -> NotePage:
    return await client.session.send_request(
        NotePoll(method="events/poll", params={"name": "nm.note", "cursor": cursor}),
        NotePage,
    )


def proposal(soil: str) -> dict[str, Any]:
    objective = {
        "id": OBJECTIVE,
        "author": AGENT,
        "words": "Tell me when this probe reads dry.",
        "subjects": ["bench"],
        "sources": [soil],
        "maintain": [],
        "rules": [RULE],
        "tell": {"default": "summary", "route": ROUTE},
        "expires": EXPIRES,
    }
    rule = {
        "id": RULE,
        "objective": OBJECTIVE,
        "author": AGENT,
        "label": "Dry soil",
        "inputs": [
            {
                "id": "soil",
                "ref": soil,
                "kind": "measured",
                "producer": soil,
                "max_age_ms": 4_000,
                "attest": "vouched",
            }
        ],
        "condition": {"id": "dry", "input": "soil", "op": "gt", "value": 26_100},
        "hold_ms": 1_000,
        "rearm": {"after_clear_ms": 0},
        "cooldown_ms": 0,
        "effect": {"tell": {"level": "wake", "route": ROUTE, "evidence": "summary"}},
        "expires": EXPIRES,
    }
    return {"action": "propose", "objective": objective, "rules": [rule]}


async def main(home: Path) -> None:
    async with connect(PROFILE, home) as (lab, local, client):
        soil = f"{lab.thing}/soil_raw"
        before = await call(client, "nm_observe", {"mode": "snapshot"})
        wet = next(f for f in before["facts"] if f["fact"] == "soil_raw")
        assert wet["simulated"] and wet["kind"] == "measured" and wet["value"] == 24_718
        offered = await call(client, "nm_objective", proposal(soil))
        assert offered["objective"]["state"] == "proposed", offered
        print("simulated objective proposed")

        premature = await call(
            client,
            "nm_objective",
            {"action": "arm", "id": RULE, "digest": offered["rules"][0]["digest"]},
        )
        assert premature["refused"]["field"] == "replay", premature
        tested = await call(
            client, "nm_objective", {"action": "test", "id": RULE, "replay_since": "PT1H"}
        )
        replay = tested["replay"]
        assert replay["passed"] and replay["arm_mode"] == "grant"
        assert replay["samples"] >= 1 and replay["fired"] == 0
        assert replay["would_exceed_budget"] is False
        print("simulated replay passed with no excess wakes")

        armed = await call(
            client, "nm_objective", {"action": "arm", "id": RULE, "digest": tested["digest"]}
        )
        active = await call(
            client,
            "nm_objective",
            {"action": "arm", "id": OBJECTIVE, "digest": offered["objective"]["digest"]},
        )
        assert (armed["state"], active["state"]) == ("armed", "active")
        print("simulated rule armed | objective active")

        adc = lab.machine.adcs[SOIL_PIN]

        async def sample(raw: int) -> None:
            def set_input() -> None:
                adc.raw = raw
                lab.advance(2_000)

            await local.call(lambda core: (set_input(), core.tick()))

        start = await notes(client)
        for raw in (27_000, 27_000, 24_718, 27_000, 27_000):
            await sample(raw)
        page = await notes(client, start.cursor)
        (wake,) = page.events
        assert wake["name"] == "nm.note" and wake["data"]["kind"] == "wake", wake
        counts = await local.call(
            lambda core: [
                (entry.body["state"], entry.body["route"])
                for entry in core.journal.entries(kinds=("occurrence",), key=RULE)
            ]
        )
        assert counts == [("fired", ROUTE), ("collapsed", ROUTE)], counts
        print("simulated wake budget 1/hour and 1/day | 1 wake, 1 collapsed")

        await sample(OPEN_MAX)
        missing = await call(client, "nm_observe", {"mode": "snapshot"})
        probe = next(f for f in missing["facts"] if f["fact"] == "soil_raw")
        assert (probe["state"], probe["why"], probe["value"]) == ("unknown", "open_circuit", None)
        last_value = probe["last_valid"]["value"]
        assert last_value == 27_000 and not lab.machine.Pin.outputs
        print(f"simulated soil_raw {probe['state']} / {probe['why']} | last {last_value}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
