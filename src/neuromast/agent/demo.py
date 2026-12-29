"""Exercise a generated local profile against a disposable fleet and replay a lost wake."""

import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neuromast.client import Client, Options
from neuromast.fleet import Fleet
from neuromast.fleet.cli import initialize_demo

from .inbox import locked
from .profiles import setup
from .wait import wait_fleet


async def check(host: str, home: Path) -> dict[str, Any]:
    """Use the generated command and args in a real MCP client, independent of a host UI."""
    profile = setup(host, home)
    config = profile["config"]
    if profile["config_format"] == "toml":
        server = tomllib.loads(config)["mcp_servers"]["neuromast_fleet"]
    else:
        server = config["mcpServers"]["neuromast_fleet"]
    options = Options(server=[server["command"], *server["args"]], timeout_s=90)
    try:
        async with Client(options) as client:
            inventory = await client.fleet("inventory")
            status = await client.fleet("status")
    except Exception:
        raise ValueError("could not read this site over stdio, check the installation") from None
    if inventory.get("access") != "read" or "health" not in status:
        raise ValueError("could not verify read-only access and status")
    return {
        "host": host,
        "transport": "stdio",
        "host_app_tested": False,
        "access": "read",
        "health": status["health"],
    }


async def demo(host: str) -> dict[str, Any]:
    with TemporaryDirectory(prefix="neuromast-demo-") as temp:
        home, state = Path(temp) / "site", Path(temp) / "inbox"
        plan = initialize_demo(home, run=False)

        def receive() -> dict[str, Any]:
            with locked(state) as inbox:
                return wait_fleet(inbox, home, None, True, None)

        if receive()["pending"] is not None:
            raise ValueError("unexpected initial wake")
        with Fleet(home) as fleet:
            result = fleet.deploy(plan["revision"])
            try:
                first = receive()["pending"]
                replay = receive()["pending"]
                if (
                    not first
                    or first != replay
                    or result["outcome"] != "ok"
                    or first["current"]["health"] != "healthy"
                ):
                    raise ValueError("simulation did not reproduce the saved wake")
                handshake = await check(host, home)
                with locked(state) as inbox:
                    inbox.ack(replay["id"])
                if receive()["pending"] is not None:
                    raise ValueError("accepted simulation wake reappeared")
            finally:
                fleet.stop()
            stopped = fleet.status()["health"] == "stopped"
        return {
            "simulated": True,
            **handshake,
            "wake_replayed": True,
            "accepted": True,
            "sampling_stopped": stopped,
            "advice": result["facts"]["advice"]["value"],
        }
