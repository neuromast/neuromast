"""One gateway on one simulated board, served over HTTP to two clients. Simulated only.

Client A holds the read-only grant (`agent:second-host-1`); client B holds the act grant
(`agent:claude-code-1`). Each has its own token, and one `neuromast serve --http` serves both.

Under `neuromast serve --sim` no agent pulse reaches the node, since the authority service
shares the server's account (SP-24). Here it runs in this process and stands in for one under
its own account. It is marked simulated, so it drives only the simulated node, which runs here
too. The clock is set inside the design's fixture window, `approval:lamp-window-1`, which the
owner approved for 19:00 to 19:15 on 22 November 2026.

Run as `python rig.py READ_TOKEN_FILE ACT_TOKEN_FILE`; it prints the server's URL on stderr.
"""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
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
from neuromast.owner import FIXTURE_THING, fixture
from neuromast.sim.plant import FW, MANIFEST
from neuromast.sim.port import Memory, RealClock, SimPort
from neuromast.wiring import Local, Opened, read_token, token_digest

HERE = Path(__file__).resolve().parent
READER = "agent:second-host-1"
ACTOR = "agent:claude-code-1"
IN_WINDOW = parse_iso("2026-11-22T19:00:01Z")
UPTIME_MS = 100_000
"""The node's clock at start: past its 60 s inhibit after boot."""


def window_clock() -> Callable[[], int]:
    """Epoch milliseconds that start inside the fixture window and run at the wall's pace."""
    began = time.monotonic()
    return lambda: IN_WINDOW + int((time.monotonic() - began) * 1000)


def approval(thing: str, grant: dict[str, Any]) -> dict[str, Any]:
    """The fixture window's approval, moved onto `thing` and the act grant as moved there."""
    text = (HERE / "approval-window.json").read_text()
    moved = json.loads(text.replace(FIXTURE_THING, thing.rpartition(":")[2]))
    return moved | {"subject_digest": grant["digest"]}


def open_rig(home: Path, clock: Callable[[], int]) -> Opened:
    """The gateway over an in-process node and authority service, both simulated."""
    with contextlib.ExitStack() as stack:
        stack.callback(shutil.rmtree, home, ignore_errors=True)
        service = Service(home / "authority.db", clock)
        stack.callback(service.close)
        port = SimPort(RealClock(UPTIME_MS), Memory())
        port.node.open_window()
        thing = service.pair(port, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
        installed = fixture("nm-sim-plant.installed.json", thing)
        service.put_thing(installed)
        act = fixture("grant.json", thing)
        act["digest"] = record_digest(act)
        service.put_grant(act)
        read = fixture("grant-reader.json", thing)
        read["digest"] = record_digest(read)
        service.put_grant(read)
        service.put_approval(approval(thing, act))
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
        close = stack.pop_all().close
    return core, close


def gateway() -> Local:
    """The factory `neuromast serve --gateway` calls: two principals, one token each."""
    tokens = {
        token_digest(read_token(Path(sys.argv[1]))): READER,
        token_digest(read_token(Path(sys.argv[2]))): ACTOR,
    }
    home = Path(tempfile.mkdtemp(prefix="nm-two-clients-"))
    clock = window_clock()
    return Local(lambda: open_rig(home, clock), tokens, clock)


if __name__ == "__main__":
    serve = ["serve", "--gateway", "__main__:gateway", "--http", "127.0.0.1:0"]
    raise SystemExit(main([*serve, "--token-file", sys.argv[1], "--token-file", sys.argv[2]]))
