"""A grant revoked or expired mid-session pauses the channel; the stdio server keeps answering."""

import anyio
import pytest
from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter
from test_serve_channel import Gateway, read_note, stdio

from neuromast.mcp.seam import GatewayError, NoteKind, NotePage

pytestmark = pytest.mark.anyio


class Revocable(Gateway):
    def __init__(self) -> None:
        super().__init__()
        self.refused = anyio.Event()

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        try:
            return await super().notes(principal, cursor, kinds, objective, limit, max_age_ms)
        except GatewayError:
            self.refused.set()
            raise


async def test_a_revoked_grant_pauses_the_channel_without_ending_the_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Revocable()
    gateway.release_record.set()
    async with stdio(monkeypatch, gateway) as (incoming, outgoing):
        granted = gateway.grants["agent:act"]
        gateway.grants["agent:act"] = frozenset()  # the owner revokes, or the grant expires
        held = gateway.add_note()
        await gateway.refused.wait()
        request = '{"jsonrpc":"2.0","id":3,"method":"tools/list"}'
        await incoming.send(SessionMessage(jsonrpc_message_adapter.validate_json(request)))
        answer = (await outgoing.receive()).message.model_dump()
        assert answer["id"] == 3 and "result" in answer
        gateway.grants["agent:act"] = granted  # a new grant: the channel picks up again
        assert await read_note(outgoing) == held["id"]
        await incoming.aclose()
    err = capsys.readouterr().err
    assert err.count("channel paused") == 1 and "Traceback" not in err


async def test_the_fake_gateway_refuses_notes_without_observe() -> None:
    with pytest.raises(GatewayError):
        await Gateway().notes("agent:stopper", "j0", frozenset({"wake"}), None, 1, None)
