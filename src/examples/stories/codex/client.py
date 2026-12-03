"""Check the two Codex configs against the simulator, and refuse the write a Codex agent would try.

Run it from `src/`. It reads `stdio.toml` and `http.toml` as Codex would, starts the same servers
and makes the same calls over the same transports. It does not run Codex: `live.py` does that.
"""

import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
import mcp
from anyio.streams.buffered import BufferedByteReceiveStream
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from neuromast import Client, Options, Refusal

HERE = Path(__file__).parent
SRC = HERE.parents[2]
PLACEHOLDER = "/path/to/neuromast/src"
READ = ["nm_describe", "nm_observe"]


def server_table(name: str) -> dict[str, Any]:
    """The `[mcp_servers.neuromast]` table of one config file."""
    config = tomllib.loads((HERE / name).read_text())
    assert list(config) == ["mcp_servers"] and list(config["mcp_servers"]) == ["neuromast"]
    return config["mcp_servers"]["neuromast"]


def stdio_command(home: Path) -> list[str]:
    """The command Codex starts, with this checkout for src/ and a scratch simulator home."""
    table = server_table("stdio.toml")
    args: list[str] = table["args"]
    assert table["command"] == "uv" and PLACEHOLDER in args
    assert args[-3:] == ["serve", "--sim", "--no-channel"] and "--act" not in args
    args = [str(SRC) if word == PLACEHOLDER else word for word in args]
    return ["uv", *args, "--home", str(home)]


async def over_stdio(home: Path) -> None:
    command = stdio_command(home)
    print("stdio:", *command[:2], *command[4:-2])
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with mcp.Client(params) as session:
        tools = [tool.name for tool in (await session.list_tools()).tools]
        card: Any = (await session.call_tool("nm_describe", {})).structured_content
    assert tools == READ and card["scopes"] == ["observe"] and card["simulated"] is True
    print("tools:", *tools)
    print("scopes:", *card["scopes"], "simulated:", card["simulated"])


async def started(server: anyio.abc.Process) -> str:
    """The URL a `serve --http` process prints on stderr."""
    assert server.stderr is not None
    stderr = BufferedByteReceiveStream(server.stderr)
    with anyio.fail_after(60):
        line = await stderr.receive_until(b"\n", 4096)
        while b"Streamable HTTP on " not in line:
            line = await stderr.receive_until(b"\n", 4096)
    return line.decode().rpartition(" ")[2]


async def over_http(home: Path) -> None:
    table = server_table("http.toml")
    address = urlsplit(str(table["url"]))
    assert (address.scheme, address.hostname, address.path) == ("http", "127.0.0.1", "/mcp")
    variable: str = table["bearer_token_env_var"]
    print("http:", table["url"], "bearer from", variable)

    serve = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(home)]
    serve += ["--http", "127.0.0.1:0", "--no-channel"]
    async with await anyio.open_process(serve, cwd=SRC, stderr=subprocess.PIPE) as server:
        url = await started(server)
        # Codex reads the token from the named variable; the owner exports it from read.token.
        os.environ[variable] = (home / "read.token").read_text().strip()
        async with httpx2.AsyncClient() as anonymous:
            print("no token:", (await anonymous.post(url, json={})).status_code)
        headers = {"Authorization": f"Bearer {os.environ[variable]}"}
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            mcp.Client(streamable_http_client(url, http_client=http)) as session,
        ):
            tools = [tool.name for tool in (await session.list_tools()).tools]
        assert tools == READ
        print("tools:", *tools)
        async with Client(Options(url=url, token=os.environ[variable])) as client:
            card: Any = await client.describe()
            facts = await client.observe()
            refused = await client.stop(f"{card['things'][0]['id']}/lamp")
        server.terminate()
        with anyio.fail_after(10):
            await server.wait()
    for fact in facts[:2]:
        assert fact["simulated"] is True and fact["state"] == "fresh"
        print("fact:", fact["fact"], fact.get("unit", "(no unit)"), fact["state"], "simulated")
    assert isinstance(refused, Refusal)
    assert (refused.reason, refused.field, refused.enforcer) == ("denied", "scope", "gateway")
    print("write: stop lamp refused:", refused.reason, refused.field)
    print(refused.explanation)


async def main(scratch: Path) -> None:
    await over_stdio(scratch / "stdio")
    await over_http(scratch / "http")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
