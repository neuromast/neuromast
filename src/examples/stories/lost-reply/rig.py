"""A stand-in for a deployment whose authority service has its own account. Simulated only.

Under `neuromast serve --sim` no agent pulse reaches the node, since the authority service
shares the server's account (SP-24). Here it runs in this process and stands in for one under
its own account. It is marked simulated, so it drives only the simulated node, which runs here
too. The clock is set inside the design's fixture window, `approval:lamp-window-1`, which the
owner approved for 19:00 to 19:15 on 22 November 2026. The node drops replies as told.

Run as `python rig.py TOKEN_FILE LOST_REPLIES`; it serves MCP on stdio through
`neuromast serve --gateway`.
"""

import asyncio
import contextlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from neuromast.cli import main
from neuromast.contract.canonical import digest
from neuromast.gateway import AuthorityClient, DriverHost, InProcess, Journal, SerialSession
from neuromast.gateway import Gateway as Core
from neuromast.gateway.authority import Service
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import parse_iso
from neuromast.mcp.seam import JsonObject
from neuromast.owner import FIXTURE_THING, fixture
from neuromast.sim.plant import FW, MANIFEST
from neuromast.sim.port import Clock, Memory, SimPort
from neuromast.wiring import Local, Opened, read_token, token_digest

HERE = Path(__file__).resolve().parent
AGENT = "agent:claude-code-1"
IN_WINDOW = parse_iso("2026-11-22T19:00:01Z")
UPTIME_MS = 100_000
"""The node's clock at start: past its 60 s inhibit after boot."""


def approval(thing: str, grant: dict[str, Any]) -> dict[str, Any]:
    """The fixture window's approval, moved onto `thing` and the grant as moved there."""
    text = (HERE / "approval-window.json").read_text()
    moved = json.loads(text.replace(FIXTURE_THING, thing.rpartition(":")[2]))
    return moved | {"subject_digest": grant["digest"]}


def open_rig(home: Path, lost_replies: int, clock: Callable[[], int], node: Clock) -> Opened:
    """The gateway over an in-process node and authority service, both simulated."""
    with contextlib.ExitStack() as stack:
        stack.callback(shutil.rmtree, home, ignore_errors=True)
        service = Service(home / "authority.db", clock)
        stack.callback(service.close)
        port = SimPort(node, Memory())
        port.node.open_window()
        thing = service.pair(port, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
        installed = fixture("nm-sim-plant.installed.json", thing)
        service.put_thing(installed)
        grant = fixture("grant.json", thing)
        grant["digest"] = record_digest(grant)
        service.put_grant(grant)
        service.put_approval(approval(thing, grant))
        # The stand-in: another uid, as if the service ran under its own account.
        authority = AuthorityClient(InProcess(service), gateway_uid=os.geteuid() + 1)
        session = SerialSession(port, thing, authority.link_key(thing))
        session.hello()
        drivers = DriverHost(clock)
        drivers.attach(installed, session, simulated=True)
        journal = Journal(home / "journal.db", os.urandom(32), clock)
        stack.callback(journal.close)
        core = Core(journal, drivers, authority, clock)
        core.tick()
        port.lose_reply = lost_replies
        close = stack.pop_all().close
    return core, close


def gateway() -> Local:
    """The factory `neuromast serve --gateway` calls: one agent, its token from TOKEN_FILE."""
    token = read_token(Path(sys.argv[1]))
    home = Path(tempfile.mkdtemp(prefix="nm-lost-reply-"))
    node = Clock(UPTIME_MS)
    observed = asyncio.Event()

    def clock() -> int:
        return IN_WINDOW + node() - UPTIME_MS

    class Story(Local):
        """Separate the two observations even if the host pauses the client mid-pulse."""

        async def run(self, every_s: float = 1.0) -> None:
            # This fixture controls both simulated time and when the gateway
            # polls. Otherwise a poll could settle the pulse before the first
            # lookup, even with the node clock frozen.
            await observed.wait()
            node.ms += 500
            await super().run(every_s)

        async def observe(self, principal: str, args: JsonObject) -> JsonObject:
            answer = await super().observe(principal, args)
            if args.get("mode") == "command":
                observed.set()
            return answer

    tokens = {token_digest(token): AGENT}
    return Story(lambda: open_rig(home, int(sys.argv[2]), clock, node), tokens, clock)


if __name__ == "__main__":
    serve = ["serve", "--gateway", "__main__:gateway", "--token-file", sys.argv[1]]
    raise SystemExit(main([*serve, "--no-channel"]))
