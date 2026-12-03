"""Serve over scripted stdio streams with a simulated gateway and controlled back-pressure."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import anyio
import pytest
from anyio import wait_all_tasks_blocked
from fake_gateway import FakeGateway
from mcp.shared._context_streams import (
    ContextReceiveStream,
    ContextSendStream,
    create_context_streams,
)
from mcp.shared.message import SessionMessage
from mcp_types import JSONRPCNotification, jsonrpc_message_adapter

from neuromast.mcp import channel, serve
from neuromast.mcp.seam import Delivery, NoteKind, NotePage

pytestmark = pytest.mark.anyio


class Gateway(FakeGateway):
    def __init__(self) -> None:
        super().__init__()
        self.subscribed = anyio.Event()
        self.fetched = anyio.Event()
        self.recording = anyio.Event()
        self.release_record = anyio.Event()

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        page = await super().notes(principal, cursor, kinds, objective, limit, max_age_ms)
        if cursor is None:
            self.subscribed.set()
        elif page.notes:
            self.fetched.set()
        return page

    async def record_delivery(
        self,
        principal: str,
        note: str,
        delivery: str,
        route: str | None,
        outcome: Delivery,
        attempt: int,
    ) -> None:
        self.recording.set()
        await self.release_record.wait()
        await super().record_delivery(principal, note, delivery, route, outcome, attempt)


@asynccontextmanager
async def stdio(
    monkeypatch: pytest.MonkeyPatch, gateway: Gateway
) -> AsyncGenerator[
    tuple[ContextSendStream[SessionMessage | Exception], ContextReceiveStream[SessionMessage]]
]:
    incoming, read = create_context_streams[SessionMessage | Exception]()
    write, outgoing = create_context_streams[SessionMessage]()

    @asynccontextmanager
    async def transport() -> AsyncGenerator[
        tuple[ContextReceiveStream[SessionMessage | Exception], ContextSendStream[SessionMessage]]
    ]:
        async with read, write:
            yield read, write

    monkeypatch.setattr(serve, "stdio_server", transport)
    with anyio.fail_after(5):
        async with incoming, outgoing, anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: serve.serve_stdio(gateway, "token-act", push_every_s=0.001))
            for data in (
                '{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
                '{"protocolVersion":"2025-11-25","capabilities":{},'
                '"clientInfo":{"name":"test","version":"0"}}}',
                '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
            ):
                await incoming.send(SessionMessage(jsonrpc_message_adapter.validate_json(data)))
                if '"id"' in data:
                    response = (await outgoing.receive()).message.model_dump()
                    assert "result" in response
            await gateway.subscribed.wait()
            yield incoming, outgoing


async def read_note(outgoing: ContextReceiveStream[SessionMessage]) -> str:
    message = (await outgoing.receive()).message
    assert isinstance(message, JSONRPCNotification) and message.method == channel.METHOD
    assert message.params is not None
    return str(message.params["meta"]["note"])


async def test_channel_back_pressure_does_not_report_delivery_until_the_stream_accepts_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = Gateway()
    gateway.release_record.set()
    async with stdio(monkeypatch, gateway) as (incoming, outgoing):
        note = gateway.add_note()
        await gateway.fetched.wait()
        await wait_all_tasks_blocked()
        assert gateway.deliveries == []
        assert await read_note(outgoing) == note["id"]
        await gateway.recording.wait()
        await incoming.aclose()
        with pytest.raises(anyio.EndOfStream):
            await outgoing.receive()
    assert [(d[1], d[4]) for d in gateway.deliveries] == [(note["id"], "written")]


async def test_shutdown_preserves_an_inflight_receipt_and_sends_a_new_note_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = Gateway()
    async with stdio(monkeypatch, gateway) as (incoming, outgoing):
        first = gateway.add_note()
        assert await read_note(outgoing) == first["id"]
        await gateway.recording.wait()
        await incoming.aclose()
        await wait_all_tasks_blocked()
        during_shutdown = gateway.add_note()
        gateway.release_record.set()
        assert await read_note(outgoing) == during_shutdown["id"]
        with pytest.raises(anyio.EndOfStream):
            await outgoing.receive()
    assert [(d[1], d[4]) for d in gateway.deliveries] == [
        (first["id"], "written"),
        (during_shutdown["id"], "written"),
    ]


async def test_shutdown_reports_back_pressure_and_preserves_the_note_for_cursor_recovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = Gateway()
    last_seen = f"j{gateway.rev}"
    async with stdio(monkeypatch, gateway) as (incoming, _):
        pending = gateway.add_note()
        await gateway.fetched.wait()
        await wait_all_tasks_blocked()
        await incoming.aclose()
    assert "Recover pending notes with nm_observe mode=changes" in capsys.readouterr().err
    assert gateway.deliveries == []
    recovered = await gateway.observe("agent:act", {"mode": "changes", "cursor": last_seen})
    assert recovered["notes"] == [pending]
