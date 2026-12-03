"""An over-long pulse is refused with its limit; each refusal names its enforcer and next step."""

import tempfile
from pathlib import Path
from typing import Any

import anyio

from neuromast import Client, Options, Refusal


async def main(home: Path) -> None:
    # Simulated: the node's clock starts at 54 s, so its 60 s inhibit after boot ends in seconds.
    async with Client(Options(home=home, act=True, tick_ms=54_000)) as client:
        card: Any = await client.describe()
        lamp = f"{card['things'][0]['id']}/lamp"

        # 1. Check first. The gateway holds the lamp's limit: 500 ms a pulse.
        over = await client.request(lamp, {"for_ms": 900}, dry_run=True)
        assert isinstance(over, Refusal) and over.reason == "out_of_range"
        assert (over.field, over.value, over.bound, over.unit) == ("for_ms", 900, 500, "ms")
        print(over.explanation)

        # 2. Send a value inside the bound. The node inhibits outputs for one budget
        #    period after boot, so it refuses for now and says when to retry.
        inside = await client.request(lamp, {"for_ms": 400}, dry_run=True)
        assert isinstance(inside, Refusal) and inside.reason == "inhibited"
        assert (inside.enforcer, inside.field, inside.retry) == ("device", "budget_lost", "later")
        print(inside.explanation)

        # 3. Wait as told, then check again with a new cmd. The dry run passes; nothing moved.
        await anyio.sleep((inside.retry_after_ms or 0) / 1000 + 0.2)
        passed = await client.request(lamp, {"for_ms": 400}, dry_run=True)
        assert not isinstance(passed, Refusal) and passed["dry"] is True
        print("dry run passed:", passed["receipt"])

        # 4. A live request needs the owner's approved window and an authority service
        #    under its own account; the simulator's runs under the server's account.
        live = await client.request(lamp, {"for_ms": 400}, cmd="basil-blink-1")
        assert isinstance(live, Refusal)
        assert (live.enforcer, live.field, live.retry) == ("authority", "authority", "after_owner")
        print(live.explanation)

        # 5. Read the recorded outcome by cmd, rather than sending the request again.
        outcome: Any = await client.command("basil-blink-1")
        assert outcome["refused"]["field"] == "authority"
        print("recorded:", outcome["receipt"], outcome["refused"]["reason"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder) / "sim")
