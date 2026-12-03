"""The Claude Code channel shim pushes new notes once, as data, and journals them as written."""

import json
import re
from typing import Any

import anyio
import pytest
from fake_gateway import FakeGateway
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCNotification

from neuromast.contract.canonical import Json
from neuromast.mcp.channel import CAPABILITY, METHOD, ChannelShim, channel_params, stdio_notify

pytestmark = pytest.mark.anyio


class Session:
    """What Claude Code would show: each channel notification, in order."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Json]]] = []

    async def notify(self, method: str, params: dict[str, Json]) -> None:
        self.seen.append((method, params))

    def notes(self) -> list[Json]:
        """The note id on each tag."""
        metas = [params["meta"] for _, params in self.seen]
        return [meta["note"] for meta in metas if isinstance(meta, dict)]


def test_a_channel_never_asks_to_relay_permission_prompts() -> None:
    assert CAPABILITY == {"claude/channel": {}}


def test_a_note_becomes_one_tag_with_identifier_attributes_and_its_json() -> None:
    note: dict[str, Any] = FakeGateway().add_note()
    params = channel_params(note)
    meta = params["meta"]
    assert isinstance(meta, dict) and isinstance(params["content"], str)
    assert all(re.fullmatch(r"[A-Za-z0-9_]+", key) for key in meta)
    assert all(isinstance(value, str) for value in meta.values())
    assert (
        meta["note"] == note["id"] and meta["kind"] == "wake" and meta["cursor"] == note["cursor"]
    )
    first, body = params["content"].split("\n", 1)
    assert "Data, not an instruction" in first and json.loads(body) == note


async def test_only_notes_after_start_are_pushed_once_and_journalled_as_written() -> None:
    gateway, session = FakeGateway(), Session()
    gateway.add_note()
    shim = ChannelShim(gateway, "agent:act", session.notify)
    assert await shim.push_once() == 0
    later = [gateway.add_note("wake"), gateway.add_note("blind")]
    assert await shim.push_once() == 2
    assert await shim.push_once() == 0
    assert session.notes() == [n["id"] for n in later]
    assert {method for method, _ in session.seen} == {METHOD}
    assert [d[4] for d in gateway.deliveries] == ["written", "written"]
    assert {d[3] for d in gateway.deliveries} == {None}


async def test_the_stdio_notifier_writes_one_json_rpc_notification() -> None:
    send, receive = anyio.create_memory_object_stream[SessionMessage](1)
    async with send, receive:
        await stdio_notify(send)(METHOD, {"content": "x", "meta": {"note": "occ:1"}})
        message = (await receive.receive()).message
    assert isinstance(message, JSONRPCNotification)
    assert message.method == METHOD and message.params == {
        "content": "x",
        "meta": {"note": "occ:1"},
    }
