"""Two independent simulations on a single stdio connection, in an empty temporary home."""

import asyncio
import sys
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neuromast import Client, Options, Refusal
from neuromast.fleet.schema import decode


async def main(home: Path) -> None:
    command = [
        sys.executable,
        "-m",
        "neuromast.cli",
        "serve",
        "--sim",
        "--act",
        "--no-channel",
        "--fleet-demo",
        "--home",
        str(home),
    ]
    async with Client(Options(server=command)) as client:
        card: Any = await client.describe()
        lamp = card["things"][0]["id"] + "/lamp"
        assert await client.observe()
        print("Simulated gateway connected. The lamp has a separate stop.")

        program = decode(files("neuromast.fleet").joinpath("demo-program.json").read_bytes())
        inventory: Any = await client.fleet("inventory")
        assert inventory["access"] == "operate"
        plan: Any = await client.fleet("plan", program=program)
        rev = plan["revision"]
        assert not plan["requires_owner"]
        assert (await client.fleet("preflight", revision=rev))["next"] == "deploy"
        replay: Any = await client.fleet(
            "replay", revision=rev, readings={"raw": None, "warmth": 26}
        )
        assert replay["facts"]["advice"]["value"] is None
        assert replay["facts"]["warmth"]["state"] == "fresh"
        print("Simulated soil loss left temperature available and advice unknown.")

        review: Any = await client.fleet("review", revision=rev)
        assert review["revision"] == rev and review["changes"]["base"] is None
        before = review["state_id"]
        await client.fleet("deploy", revision=rev, if_state=before)
        # Read back the operation, even if the client did not save its reply.
        receipt = await client.fleet("history", receipt=before)
        assert receipt["revision"] == rev and receipt["outcome"] == "ok"
        status: Any = await client.fleet("status")
        assert status["active"] == rev
        advice = status["last"]["facts"]["advice"]
        assert advice["simulated"] and advice["state"] == "fresh"
        print("Deployment confirmed. Advice from simulated readings", advice["value"])

        check = await client.request(lamp, {"for_ms": 900}, dry_run=True)
        assert isinstance(check, Refusal) and check.reason == "out_of_range"
        assert check.bound == 500 and check.unit == "ms"
        print("Simulated dry run refused a 900 ms pulse. The limit is 500 ms.")
        assert not (await client.fleet("stop"))["running"]
        stopped: Any = await client.stop(lamp)
        assert stopped["latched"] and stopped["state"] == "safe"
        assert (await client.fleet("status"))["health"] == "stopped"
        print("Sampling stopped. Simulated lamp stop latched.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(main(Path(directory) / "gateway"))
