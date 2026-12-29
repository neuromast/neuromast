"""Black-box sessions with a real connection loss on either side of a commit."""

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from neuromast import Client, Options
from neuromast.errors import FleetOutcomeUnknown, FleetToolError
from neuromast.fleet import Fleet

from .test_runtime import candidate, setup

GONE = """
import os, sys
from neuromast.cli import main
from neuromast.fleet import cycle
from neuromast.fleet.server import Surface

original = Surface.call

def lose_reply(self, method, args, **kwargs):
    result = original(self, method, args, **kwargs)
    if method == "nm_fleet_deploy":
        os._exit(37)
    return result

if sys.argv[1] == "during":
    cycle.classify = lambda *args: os._exit(37)
else:
    Surface.call = lose_reply

raise SystemExit(main(["fleet", "--home", sys.argv[2], "serve", "--operate"]))
"""


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["during", "after"])
async def test_python_client_reconnects_and_reads_back_an_operation(
    tmp_path: Path, phase: str
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as site:
        proposal = site.plan(candidate())
    rev, state = proposal["revision"], proposal["state_id"]
    command = [sys.executable, "-c", GONE, phase, str(tmp_path)]
    async with Client(Options(server=command, timeout_s=10)) as client:
        with pytest.raises(ValueError, match="if_state"):
            await client.fleet("deploy", revision=rev)
        with pytest.raises(FleetOutcomeUnknown) as lost:
            await client.fleet("deploy", revision=rev, if_state=state)
    assert lost.value.state_id == state and lost.value.operation == "deploy"
    assert state in str(lost.value) and "history" in str(lost.value)
    reconnect = [sys.executable, "-m", "neuromast.cli", "fleet", "--home", str(tmp_path), "serve"]
    async with Client(Options(server=reconnect)) as client:
        receipt: Any = await client.fleet("history", receipt=state)
        status: Any = await client.fleet("status")
        if phase == "after":
            assert receipt["outcome"] == "ok"
            assert status["active"] == rev and status["health"] == "healthy"
        else:
            assert receipt["outcome"] == "unknown"
            assert status["active"] is None and status["health"] == "unconfirmed"
        with pytest.raises(FleetToolError) as denied:
            await client.fleet("stop")
        assert denied.value.reason == "access_denied" and denied.value.next == "list_tools"
        with pytest.raises(FleetToolError) as blocked:
            await client.fleet("acknowledge", operation=state)
        assert blocked.value.reason == "access_denied"
    with Fleet(tmp_path) as site:
        assert sum(e["action"] == "started" for e in site.history()) == 1


@pytest.mark.parametrize("name", ["agent", "one_session", "rehearse_turn"])
def test_documented_agent_examples_use_the_real_local_protocol(name: str) -> None:
    directory = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    done = subprocess.run(
        [sys.executable, str(directory / f"{name}.py")],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=45,
        check=True,
    )
    expected = "output.txt" if name == "agent" else f"{name}.txt"
    assert done.stdout == (directory / expected).read_text()
