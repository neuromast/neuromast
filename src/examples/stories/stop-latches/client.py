"""A stop latches on the device; until a person resets it there, nothing on that domain starts."""

import tempfile
from pathlib import Path
from typing import Any

import anyio

from neuromast import Client, Options, Refusal


async def main(home: Path) -> None:
    async with Client(Options(home=home, act=True)) as client:
        card: Any = await client.describe()
        thing = card["things"][0]["id"]

        stopped: Any = await client.stop(f"{thing}/lamp")
        assert (stopped["state"], stopped["latched"]) == ("safe", True)
        print("stop:", stopped["state"], "latched", stopped["latched"], stopped["receipt"])

        described: Any = await client.describe("thing", thing)
        assert "lamp" in described["thing_state"]["latched"]
        print("latched domains:", *described["thing_state"]["latched"])

        after = await client.request(f"{thing}/lamp", {"for_ms": 100}, dry_run=True)
        assert isinstance(after, Refusal)
        assert (after.reason, after.retry) == ("stop_latched", "after_local_reset")
        print(after.explanation)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder) / "sim")
