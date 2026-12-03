"""Run `serve_stdio` over the fake gateway that acts on an `nm_request`, then loses its reply.

`die` exits the process after the effect, as a crash or a kill would; `hang` never replies.
Each effect is appended to the log file named first. Simulated only.
"""

import os
import sys
from pathlib import Path

import anyio
from fake_gateway import FakeGateway

from neuromast.mcp.seam import JsonObject
from neuromast.mcp.serve import serve_stdio


class Losing(FakeGateway):
    def __init__(self, log: Path, mode: str) -> None:
        super().__init__()
        self.log, self.mode = log, mode

    async def request(
        self, principal: str, args: JsonObject, deadline_ms: int | None = None
    ) -> JsonObject:
        result = await super().request(principal, args, deadline_ms)
        if args.get("action") in ("request", "stop"):
            with self.log.open("a") as log:
                log.write(f"{args['action']} {args['cmd']}\n")
            if self.mode == "die":
                os._exit(1)
            await anyio.Event().wait()  # a reply that never comes
        return result


async def main(log: str, mode: str) -> None:
    await serve_stdio(Losing(Path(log), mode), "token-act", push_notes=False)


if __name__ == "__main__":
    anyio.run(main, sys.argv[1], sys.argv[2])
