"""A lost `nm_request` reply tells the Python caller its `cmd` and never to send it again."""

import sys
from pathlib import Path
from unittest.mock import patch

import anyio
import pytest
from fake_gateway import LAMP, THING

from neuromast import Client, Options, ServerError
from neuromast.errors import UnconfirmedError

pytestmark = pytest.mark.anyio
SCRIPT = Path(__file__).with_name("serve_dying.py")


def options(log: Path, mode: str) -> Options:
    return Options(server=[sys.executable, str(SCRIPT), str(log), mode], timeout_s=1.0)


async def test_a_server_that_dies_after_acting_names_the_cmd_to_read(tmp_path: Path) -> None:
    log = tmp_path / "effects.log"
    async with Client(options(log, "die")) as client:
        with pytest.raises(UnconfirmedError) as lost:
            await client.request(LAMP, {"for_ms": 100}, cmd="basil-blink-1")
    assert lost.value.cmd == "basil-blink-1" and isinstance(lost.value, ServerError)
    said = str(lost.value)
    assert "outcome is unknown" in said and "Client.command('basil-blink-1')" in said
    assert "do not send it again" in said
    assert log.read_text() == "request basil-blink-1\n"


async def test_a_reply_that_never_comes_names_the_cmd_to_read(tmp_path: Path) -> None:
    log = tmp_path / "effects.log"
    async with Client(options(log, "hang")) as client:
        with pytest.raises(UnconfirmedError) as lost:
            await client.request(LAMP, {"for_ms": 100})
        cmd = lost.value.cmd
        assert cmd.startswith("py-")
        # Read it back by cmd, never resend: the effect happened once.
        outcome = await client.command(cmd)
        assert isinstance(outcome, dict) and outcome["state"] == "completed"
        with pytest.raises(UnconfirmedError) as stop_lost:
            await client.stop(f"{THING}/all", cmd="stop-1")
    assert stop_lost.value.cmd == "stop-1"
    guidance = str(stop_lost.value)
    assert guidance.index("local stop") < guidance.index("Client.command('stop-1')")
    assert "observe permission" in guidance and "owner" in guidance
    assert "do not send it again" in guidance
    assert log.read_text() == f"request {cmd}\nstop stop-1\n"


async def test_a_transport_failure_leaves_the_stop_unconfirmed(tmp_path: Path) -> None:
    log = tmp_path / "effects.log"
    async with Client(options(log, "die")) as client:
        for error in (OSError("/private/path"), anyio.EndOfStream(), anyio.ClosedResourceError()):
            with (
                patch.object(client, "call", side_effect=error) as sent,
                pytest.raises(UnconfirmedError) as lost,
            ):
                await client.stop(f"{THING}/all", cmd="transport")
            sent.assert_awaited_once()
            assert lost.value.cmd == "transport" and "local stop" in str(lost.value)
            assert "/private/path" not in str(lost.value)
