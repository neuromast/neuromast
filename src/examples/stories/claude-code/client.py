"""Start the server command that `add.sh` registers with Claude Code, and read the site card.

Run it from `src/`. It checks the command after `--`; it does not run Claude Code.
"""

import os
import shlex
from pathlib import Path
from typing import Any

import anyio
import mcp
from mcp.client.stdio import StdioServerParameters

ADD = Path(__file__).with_name("add.sh")


async def main() -> None:
    words = shlex.split(ADD.read_text())
    assert words[:4] == ["claude", "mcp", "add", "neuromast"] and words[4] == "--"
    command = [os.path.expandvars(word) for word in words[5:]]
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with mcp.Client(params) as session:
        tools = [tool.name for tool in (await session.list_tools()).tools]
        card: Any = (await session.call_tool("nm_describe", {})).structured_content
    assert tools == ["nm_describe", "nm_observe"]
    assert card["simulated"] is True and card["scopes"] == ["observe"]
    print("tools:", *tools)
    print("site:", card["site"], "simulated:", card["simulated"])


if __name__ == "__main__":
    anyio.run(main)
