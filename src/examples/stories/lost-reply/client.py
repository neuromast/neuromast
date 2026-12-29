"""A pulse whose reply is lost: unknown at first, then recorded once the node reports it."""

import secrets
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio

from neuromast import Client, Options
from neuromast.owner import private

RIG = Path(__file__).with_name("rig.py")


async def main(folder: Path) -> None:
    token = folder / "agent.token"
    private(token, secrets.token_urlsafe(32) + "\n")
    # Simulated: the line drops two replies, starting with the pulse's. The second is the
    # gateway's read by cmd that follows it. See rig.py for the stand-in authority.
    server = [sys.executable, str(RIG), str(token), "2"]
    async with Client(Options(server=server)) as client:
        card: Any = await client.describe()
        lamp = f"{card['things'][0]['id']}/lamp"

        # 1. Send one pulse, once. Its reply is lost, and so is the read-back.
        sent: Any = await client.request(lamp, {"for_ms": 400}, cmd="basil-blink-1")
        assert sent["state"] == "unknown" and "basis" not in sent
        print("nm_request:", sent["state"], sent["receipt"])

        # 2. Never send it again. Read its recorded outcome by cmd.
        first: Any = await client.command("basil-blink-1")
        assert first["state"] == "unknown"
        assert first["receipt"] == sent["receipt"] != "rcpt:none"
        print("nm_observe mode=command:", first["state"], first["receipt"])

        # 3. The node reports the pulse's end itself. Read again until that is recorded.
        later: Any = first
        with anyio.fail_after(10):
            while later["state"] in ("unknown", "running"):
                await anyio.sleep(0.5)
                later = await client.command("basil-blink-1")
                assert later["receipt"] == sent["receipt"]
        assert (later["state"], later["basis"]) == ("completed", "reported")
        print("nm_observe mode=command:", later["state"], later["basis"], later["receipt"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        anyio.run(main, Path(scratch))
