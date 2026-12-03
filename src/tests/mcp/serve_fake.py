"""Run `serve_stdio` over the fake gateway, as `neuromast serve` would; nm_describe fires a rule."""

import sys

import anyio
from fake_gateway import FakeGateway

from neuromast.contract.canonical import Json
from neuromast.mcp.seam import JsonObject
from neuromast.mcp.serve import serve_stdio


class Firing(FakeGateway):
    """A gateway whose rule fires as soon as the agent reads the card."""

    async def describe(self, principal: str, args: JsonObject) -> dict[str, Json]:
        card = dict(await super().describe(principal, args))
        self.add_note()
        return card


async def main(token: str) -> None:
    await serve_stdio(Firing(), token, push_every_s=0.02)


if __name__ == "__main__":
    anyio.run(main, sys.argv[1])
