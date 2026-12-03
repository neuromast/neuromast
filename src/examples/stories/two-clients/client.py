"""Two clients on one gateway and one board: A reads, B acts, and each keeps its own grant."""

import secrets
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from neuromast import Client, Options, Refusal
from neuromast.owner import private

RIG = Path(__file__).with_name("rig.py")


def token(folder: Path, name: str) -> Path:
    """A private token file, as the owner issues one."""
    path = folder / name
    private(path, secrets.token_urlsafe(32) + "\n")
    return path


async def main(folder: Path) -> None:
    read, act = token(folder, "a-read.token"), token(folder, "b-act.token")
    server = [sys.executable, str(RIG), str(read), str(act)]
    async with await anyio.open_process(server) as process:
        assert process.stderr is not None
        lines = BufferedByteReceiveStream(process.stderr)
        line = b""
        with anyio.fail_after(30):
            while b"Streamable HTTP on " not in line:
                line = await lines.receive_until(b"\n", 4096)
        url = line.decode().rpartition(" ")[2].removesuffix("/mcp")
        try:
            await story(url, read.read_text().strip(), act.read_text().strip())
        finally:
            process.terminate()
            with anyio.fail_after(10):
                await process.wait()


async def story(url: str, read: str, act: str) -> None:
    async with Client(Options(url=url, token=read)) as a:
        grant: Any = await a.describe("grant")
        print("A:", grant["grant"]["principal"], "scopes", *grant["grant"]["scopes"])
        start: Any = await a.call("nm_observe", {"mode": "snapshot"})
        card: Any = await a.describe()
        lamp = f"{card['things'][0]['id']}/lamp"

        # 1. B, on the same server with its own token, pulses the lamp once.
        async with Client(Options(url=url, token=act)) as b:
            grant = await b.describe("grant")
            print("B:", grant["grant"]["principal"], "scopes", *grant["grant"]["scopes"])
            sent: Any = await b.request(lamp, {"for_ms": 400}, cmd="b-pulse-1")
            assert sent["state"] in ("running", "completed")
            done: Any = sent
            with anyio.fail_after(10):
                while done["state"] == "running":
                    await anyio.sleep(0.5)
                    done = await b.command("b-pulse-1")
            print("B pulse:", done["state"], done["receipt"])

            # 2. A reads the journal and finds B's pulse under B's name.
            log: Any = await a.call(
                "nm_observe", {"mode": "log", "cursor": start["cursor"], "kinds": ["receipt"]}
            )
            (entry,) = [e for e in log["entries"] if e.get("cmd") == "b-pulse-1"]
            assert entry["principal"] == "agent:claude-code-1"
            print("A log:", entry["kind"], entry["id"], entry["cmd"], "by", entry["principal"])

            # 3. A's own pulse is refused for scope, before it reaches the gateway.
            refused = await a.request(lamp, {"for_ms": 400}, cmd="a-pulse-1")
            assert isinstance(refused, Refusal)
            assert (refused.reason, refused.field) == ("denied", "scope")
            print("A pulse:", refused.reason, refused.field, refused.value)

        # 4. B has disconnected. A keeps reading.
        facts = await a.observe()
        soil = next(f for f in facts if f["fact"] == "soil_raw")
        assert (soil["state"], soil["simulated"]) == ("fresh", True)
        print("A after B left:", soil["fact"], soil["state"], "simulated")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        anyio.run(main, Path(scratch))
