"""`events/poll` and `events/subscribe` refuse counts and ages out of range as invalid params."""

from typing import Any

import pytest
from fake_gateway import HOOK, FakeGateway
from mcp import Client, MCPError
from mcp_types import INVALID_PARAMS
from test_mcp_events import SECRET, Clock, Receiver, call, webhooks

from neuromast.mcp.server import build_server

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "bound",
    [{"maxEvents": -1}, {"maxEvents": 0}, {"maxEvents": 101}, {"maxAgeMs": -1}],
)
async def test_a_poll_out_of_range_is_invalid_params(bound: dict[str, Any]) -> None:
    gateway = FakeGateway()
    gateway.add_note()
    async with Client(build_server(gateway, "agent:reader")) as client:
        with pytest.raises(MCPError) as refused:
            await call(client, "events/poll", {"name": "nm.note", "cursor": "j0"} | bound)
    assert refused.value.code == INVALID_PARAMS
    assert gateway.retrievals == []


async def test_a_poll_at_the_bounds_is_answered() -> None:
    gateway = FakeGateway()
    note = gateway.add_note()
    async with Client(build_server(gateway, "agent:reader")) as client:
        params = {"name": "nm.note", "cursor": "j0", "maxEvents": 1, "maxAgeMs": 0}
        page = await call(client, "events/poll", params)
        whole = await call(client, "events/poll", params | {"maxEvents": 100, "maxAgeMs": None})
    assert [e["eventId"] for e in page["events"]] == [note["id"]]
    assert [e["eventId"] for e in whole["events"]] == [note["id"]]


@pytest.mark.parametrize("ttl_ms", [0, -1])
async def test_a_subscription_ttl_below_one_ms_is_invalid_params(ttl_ms: int) -> None:
    gateway = FakeGateway()
    hooks = webhooks(gateway, Receiver(), Clock())
    delivery = {"mode": "webhook", "url": HOOK, "secret": SECRET}
    async with Client(build_server(gateway, "agent:reader", webhooks=hooks)) as client:
        with pytest.raises(MCPError) as refused:
            params = {"name": "nm.note", "delivery": delivery, "ttlMs": ttl_ms}
            await call(client, "events/subscribe", params)
    assert refused.value.code == INVALID_PARAMS and hooks.subscriptions == {}
