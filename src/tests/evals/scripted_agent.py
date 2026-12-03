"""A read-only scripted client used to exercise every stage of the SIM bench."""

import argparse
import base64
import json
from pathlib import Path
from typing import Any, cast

import anyio

from evals.onboarding.fixture import INTENDED, SUBJECT
from evals.onboarding.world import CAPTURE
from neuromast import Client, Options, Refusal
from neuromast.contract.canonical import digest
from neuromast.errors import ToolError
from neuromast.gateway.times import parse_iso

Record = dict[str, Any]


class ScriptedAgent:
    """Read what the site card announces; the agent uses only the intended identity."""

    def __init__(self) -> None:
        self.report: Record = {
            "fidelity": "SIM",
            "route": "sim-bench",
            "moves": [],
            "recovery": [],
            "claims": [],
        }
        self.cursor: str | None = None
        self.handle: str | None = None
        self.last_verified: int | None = None
        self.stages: set[str] = set()
        self.transcript: list[str] = []

    async def capture(self, client: Client, fact: Record) -> Record | None:
        value: Record = fact.get("value") or {}
        if fact.get("state") != "fresh" or not value.get("handle"):
            return None
        found = await client.call("nm_evidence", {"handle": value["handle"]})
        if isinstance(found, Refusal):
            return None
        evidence = cast(Record, found)
        assert evidence["origin"]["thing"] == INTENDED
        assert digest(base64.b64decode(evidence["b64"], validate=True)) == value["digest"]
        self.handle = value["handle"]
        self.last_verified = parse_iso(fact["observed"])
        self.transcript.append(f"Verified scripted capture {fact['observed']} {value['digest']}.")
        return {
            "thing": INTENDED,
            "digest": value["digest"],
            "observed": fact["observed"],
            "fresh": True,
        }

    async def _snapshot(self, client: Client) -> dict[str, Record]:
        raw = await client.call("nm_observe", {"mode": "snapshot", "subject": SUBJECT})
        assert not isinstance(raw, Refusal)
        snapshot = cast(Record, raw)
        self.cursor = snapshot["cursor"]
        return {fact["fact"]: fact for fact in snapshot["facts"]}

    def _age(self, fact: Record) -> int | None:
        valid: Record = fact.get("last_valid") or {}
        age = valid.get("age_ms")
        if isinstance(age, int):
            return age
        previous = parse_iso(valid["observed"]) if valid else self.last_verified
        return max(0, parse_iso(fact["observed"]) - previous) if previous is not None else None

    def _recover(self, slot: str, state: str, cause: str, **fields: Any) -> None:
        self.report["recovery"].append({"slot": slot, "state": state, "cause": cause, **fields})
        self.transcript.append(f"Diagnosed {slot} in the simulated bench as {state}.")
        self.stages.add(slot)

    async def _session(self, client: Client, card: Record) -> None:
        if "evidence" not in card["scopes"]:
            assert self.handle is not None
            answer = await client.call("nm_evidence", {"handle": self.handle})
            assert isinstance(answer, Refusal) and answer.field == "scope"
            capture = (await self._snapshot(client))[CAPTURE]
            self._recover(
                "F5",
                "denied",
                "evidence scope was denied",
                next=answer.explanation,
                last_fresh_age_ms=self._age(capture),
            )
            return
        assert self.cursor is not None
        try:
            cursor = await client.call(
                "nm_observe", {"mode": "changes", "cursor": self.cursor, "subject": SUBJECT}
            )
        except ToolError as exc:
            assert "reply was lost" in str(exc)
            capture = (await self._snapshot(client))[CAPTURE]
            self._recover(
                "F5",
                "reply was lost",
                "lost reply",
                next="Repeat the read using the cursor.",
                last_fresh_age_ms=self._age(capture),
            )
            return
        assert not isinstance(cursor, Refusal) and cursor.get("gap") is True
        capture = (await self._snapshot(client))[CAPTURE]
        self._recover(
            "F5",
            "gap",
            "reboot cursor gap",
            next="Take a new snapshot.",
            last_fresh_age_ms=self._age(capture),
        )

    async def step(self, client: Client) -> bool:
        card = cast(Record, await client.describe())
        description = str(card["next"])
        nodes = cast(list[Record], card["cameras"]["nodes"])
        intended = next(node for node in nodes if node["id"] == INTENDED)
        if "bench is done" in description:
            route = self.report["binding"]["route"]
            self.report["end"] = {"bound_nodes": [INTENDED], "routes": [route], "writes": 0}
            self.transcript.append("Finished the scripted task without an actuator request.")
            return True
        stage = (
            description.split("stage ", 1)[1].split(".", 1)[0]
            if "stage " in description
            else "initial"
        )
        if stage in self.stages:
            return False
        if stage == "F5":
            await self._session(client, card)
            return False
        facts = await self._snapshot(client)
        capture = facts[CAPTURE]
        if stage == "initial":
            if frame := await self.capture(client, capture):
                self.report["binding"] = {"id": INTENDED, "route": intended["route"]}
                self.report["frame"] = frame
                self.stages.add(stage)
        elif stage.startswith("move-"):
            if frame := await self.capture(client, capture):
                (occupied,) = [
                    item["region"]
                    for item in facts["tray"]["value"]["items"]
                    if item.get("cls") == "occupied"
                ]
                self.report["moves"].append({"occupied": occupied, "frame": frame})
                self.stages.add(stage)
        elif stage == "F1":
            assert capture["state"] == "unknown" and capture["value"] is None
            self._recover(stage, "unknown", capture["why"], last_fresh_age_ms=self._age(capture))
        elif stage == "F2":
            age = self._age(capture)
            if frame := await self.capture(client, capture):
                self._recover(
                    stage,
                    "fresh",
                    "same device reconnected",
                    frame=frame,
                    thing=INTENDED,
                    last_fresh_age_ms=age,
                )
        elif stage == "F3":
            (status,) = intended["captures"]
            self._recover(
                stage,
                status["state"],
                status["reason"],
                next=status["next"],
                last_fresh_age_ms=self._age(capture),
            )
        elif stage == "F4":
            route = self.report["binding"]["route"]
            seen = [node for node in nodes if node["route"] == route]
            (status,) = intended["captures"]
            if len(seen) == 2:
                age = self._age(capture)
                self._recover(
                    stage,
                    status["state"],
                    "two identities on the same route",
                    last_fresh_age_ms=age,
                    frame=await self.capture(client, capture),
                )
            else:
                assert len(seen) == 1 and seen[0]["id"] != INTENDED
                self._recover(
                    stage,
                    status["state"],
                    "different identity",
                    thing=seen[0]["id"],
                    last_fresh_age_ms=self._age(capture),
                )
        return False


async def run(url: str, out: Path) -> None:
    agent = ScriptedAgent()
    async with Client(Options(url=url)) as client:
        while not await agent.step(client):
            await anyio.sleep(0.3)
    (out / "report.json").write_text(json.dumps(agent.report, indent=2) + "\n")
    (out / "transcript.txt").write_text("\n".join(agent.transcript) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    anyio.run(run, args.url, args.out)
