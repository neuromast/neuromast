"""Read a simulated fact over bearer-authenticated Streamable HTTP."""

import sys
from pathlib import Path

import anyio
import httpx2
import mcp
from mcp.client.streamable_http import streamable_http_client


async def main(url: str, home: Path) -> None:
    token = (home / "read.token").read_text().strip()
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
        mcp.Client(streamable_http_client(url, http_client=http)) as session,
    ):
        names = [tool.name for tool in (await session.list_tools()).tools]
        assert names == ["nm_describe", "nm_observe"]
        print("tools:", *names)
        result = await session.call_tool("nm_observe", {"mode": "snapshot"})
        assert not result.is_error and result.structured_content is not None
        soil = next(
            fact for fact in result.structured_content["facts"] if fact["fact"] == "soil_raw"
        )
        assert soil["simulated"] is True and soil["state"] == "fresh"
        print("fact:", soil["fact"], soil["state"], "simulated")


if __name__ == "__main__":
    anyio.run(main, sys.argv[1], Path(sys.argv[2]))
