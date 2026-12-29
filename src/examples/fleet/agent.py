"""A local MCP agent session. Fixtures only, with an isolated, temporary inventory."""

import asyncio
import sys
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neuromast import Client, Options, Refusal
from neuromast.fleet import Site, initialize
from neuromast.fleet.schema import decode


async def main(home: Path) -> None:
    data = files("neuromast.fleet")
    initialize(home, Site.model_validate_json(data.joinpath("demo-site.json").read_bytes()))
    program = decode(data.joinpath("demo-program.json").read_bytes())
    command = [
        sys.executable,
        "-m",
        "neuromast.cli",
        "fleet",
        "--home",
        str(home),
        "serve",
        "--operate",
    ]
    async with Client(Options(server=command)) as client:

        async def call(name: str, **args: Any) -> dict[str, Any]:
            result = await client.call("nm_fleet_" + name, args)
            assert not isinstance(result, Refusal)
            return dict(result)

        inventory = await call("inventory")
        print("Registered devices", ", ".join(sorted(inventory["devices"])))
        plan = await call("plan", program=program)
        assert plan["next"] == "deploy" and not plan["requires_owner"]
        revision = plan["revision"]
        assert (await call("preflight", revision=revision))["next"] == "deploy"
        offline = await call("replay", revision=revision, readings={"raw": None, "warmth": 26})
        assert offline["facts"]["advice"]["state"] == "unknown"
        deployed = await call("deploy", revision=revision, if_state=plan["state_id"])
        assert deployed["outcome"] == "ok"
        result = await call("run", revision=revision, if_state=deployed["state_id"])
        for name in plan["order"]:
            fact = result["facts"][name]
            assert fact["state"] == "fresh" and fact["simulated"]
            print(name, fact["value"], fact["kind"], "simulated")
        assert result["facts"]["advice"]["value"] == "inspect_pot"
        assert (await call("status"))["active"] == revision
        assert not (await call("stop"))["running"]
        assert (await call("status"))["health"] == "stopped"
        print("Simulated fleet sampling stopped.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(main(Path(directory)))
