"""Each grant lists only its own tools, in a fixed order; a call outside the grant is refused."""

import tempfile
from pathlib import Path
from typing import Any

import anyio
import mcp
from mcp.client.stdio import StdioServerParameters

from neuromast import Client, Options, Refusal

READ = ["nm_describe", "nm_observe"]
ACT = ["nm_describe", "nm_observe", "nm_objective", "nm_request", "nm_routine", "nm_setup"]


async def listed(options: Options) -> list[str]:
    """The tool names `tools/list` returns to this grant."""
    command = options.command()
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with mcp.Client(params) as session:
        return [tool.name for tool in (await session.list_tools()).tools]


async def main(home: Path) -> None:
    read, act = await listed(Options(home=home)), await listed(Options(home=home, act=True))
    print("read grant:", *read)
    print("act grant:", *act)
    assert (read, act) == (READ, ACT)

    async with Client(Options(home=home)) as client:
        card: Any = await client.describe()
        refused = await client.stop(f"{card['things'][0]['id']}/lamp")
    assert isinstance(refused, Refusal)
    assert (refused.reason, refused.field, refused.retry) == ("denied", "scope", "after_owner")
    print(refused.explanation)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder) / "sim")
