"""`nm.note` by poll and by signed webhook; acknowledged is kept apart from a run that saw it."""

import base64
import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any

import pytest
from fake_gateway import HOOK, FakeGateway
from mcp import Client, MCPError
from mcp_types import Request
from pydantic import BaseModel, ConfigDict

from neuromast.mcp.events import EXTENSION, FORBIDDEN, NOT_FOUND, Events
from neuromast.mcp.server import build_server
from neuromast.mcp.webhook import (
    RETRY_DELAYS_S,
    Subscription,
    Webhooks,
    deliverable_address,
    secret_key,
    sign,
)

pytestmark = pytest.mark.anyio

KEY = bytes(range(32))
SECRET = "whsec_" + base64.b64encode(KEY).decode()
NOW_MS = 1_795_000_000_000


class Call(Request[dict[str, Any], str]):
    """A request for a method outside the core vocabulary."""


class Answer(BaseModel):
    """Whatever the method returned."""

    model_config = ConfigDict(extra="allow")


class Receiver:
    """A webhook endpoint that answers each POST with the next scripted status."""

    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.posts: list[tuple[str, bytes, dict[str, str]]] = []

    async def post(self, url: str, body: bytes, headers: Mapping[str, str]) -> int:
        self.posts.append((url, body, dict(headers)))
        status = self.statuses.pop(0)
        if status == 0:
            raise OSError("connection refused")
        return status


class Clock:
    """Wall time in milliseconds that only the test moves."""

    def __init__(self) -> None:
        self.ms = NOW_MS
        self.slept: list[float] = []

    def __call__(self) -> int:
        return self.ms

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.ms += int(seconds * 1000)


def webhooks(gateway: FakeGateway, receiver: Receiver, clock: Clock) -> Webhooks:
    return Webhooks(gateway, receiver.post, clock, clock.sleep)


async def call(client: Client, method: str, params: dict[str, Any]) -> dict[str, Any]:
    answer = await client.session.send_request(Call(method=method, params=params), Answer)
    return answer.model_dump()


async def test_the_extension_is_advertised_with_one_event_type() -> None:
    server = build_server(FakeGateway(), "agent:reader")
    async with Client(server) as client:
        listed = await call(client, "events/list", {})
    assert server.extensions == {EXTENSION: {}}
    (event,) = listed["events"]
    assert (event["name"], event["delivery"]) == ("nm.note", ["poll"])
    assert event["payloadSchema"]["additionalProperties"] is False


async def test_a_poll_from_null_starts_now_and_a_cursor_recovers_what_followed() -> None:
    gateway = FakeGateway()
    async with Client(build_server(gateway, "agent:reader")) as client:
        start = await call(
            client, "events/poll", {"name": "nm.note", "arguments": {}, "cursor": None}
        )
        note = gateway.add_note()
        later = await call(client, "events/poll", {"name": "nm.note", "cursor": start["cursor"]})
    assert start["events"] == [] and start["truncated"] is False
    (event,) = later["events"]
    assert event == {
        "eventId": note["id"],
        "name": "nm.note",
        "timestamp": note["at"],
        "data": note,
    }
    assert later["cursor"] == f"j{gateway.rev}" and later["nextPollMs"] > 0
    assert gateway.retrievals == [("agent:reader", note["id"])]


async def test_a_poll_filters_by_kind_pages_and_reports_truncation() -> None:
    gateway = FakeGateway()
    wakes = [gateway.add_note("wake") for _ in range(3)]
    gateway.add_note("summary")
    async with Client(build_server(gateway, "agent:reader")) as client:
        page = await call(
            client,
            "events/poll",
            {"name": "nm.note", "arguments": {"kinds": ["wake"]}, "cursor": "j100", "maxEvents": 2},
        )
    assert [e["eventId"] for e in page["events"]] == [n["id"] for n in wakes[:2]]
    assert page["hasMore"] is True and page["nextPollMs"] == 0 and page["truncated"] is True


@pytest.mark.parametrize(
    ("principal", "params", "code"),
    [
        ("agent:reader", {"name": "nm.other"}, NOT_FOUND),
        ("agent:reader", {"name": "nm.note", "arguments": {"kinds": ["loud"]}}, -32602),
        ("agent:stopper", {"name": "nm.note"}, FORBIDDEN),
    ],
)
async def test_a_bad_poll_is_refused_with_the_extension_codes(
    principal: str, params: dict[str, Any], code: int
) -> None:
    async with Client(build_server(FakeGateway(), principal)) as client:
        with pytest.raises(MCPError) as refused:
            await call(client, "events/poll", params)
    assert refused.value.code == code


@pytest.mark.parametrize(
    ("delivery", "code"),
    [
        ({"mode": "webhook", "url": "http://hooks.example/neuromast", "secret": SECRET}, -32602),
        ({"mode": "webhook", "url": HOOK, "secret": "whsec_c2hvcnQ="}, -32602),
        ({"mode": "push", "url": HOOK, "secret": SECRET}, -32602),
        ({"mode": "webhook", "url": "https://attacker.example/x", "secret": SECRET}, FORBIDDEN),
    ],
)
async def test_a_webhook_goes_only_to_an_owner_registered_https_route(
    delivery: dict[str, Any], code: int
) -> None:
    clock = Clock()
    server = build_server(
        FakeGateway(), "agent:reader", webhooks=webhooks(FakeGateway(), Receiver(), clock)
    )
    async with Client(server) as client:
        with pytest.raises(MCPError) as refused:
            await call(client, "events/subscribe", {"name": "nm.note", "delivery": delivery})
    assert refused.value.code == code


async def test_subscribing_twice_refreshes_one_subscription() -> None:
    gateway, clock = FakeGateway(), Clock()
    hooks = webhooks(gateway, Receiver(), clock)
    params = {"name": "nm.note", "delivery": {"mode": "webhook", "url": HOOK, "secret": SECRET}}
    async with Client(build_server(gateway, "agent:reader", webhooks=hooks)) as client:
        first = await call(client, "events/subscribe", params)
        clock.ms += 60_000
        second = await call(client, "events/subscribe", params)
        await call(client, "events/unsubscribe", {"name": "nm.note", "delivery": {"url": HOOK}})
    assert first["id"] == second["id"] and first["cursor"] == f"j{gateway.rev}"
    assert first["refreshBefore"] < second["refreshBefore"]
    assert hooks.subscriptions == {}


def _subscription() -> Subscription:
    return Subscription(
        id="sub_1",
        principal="agent:reader",
        route="route:dots",
        url=HOOK,
        key=KEY,
        kinds=frozenset({"wake"}),
        objective=None,
        cursor="j262",
        refresh_before_ms=None,
    )


def _held(hooks: Webhooks) -> Subscription:
    """A subscription the agent holds: delivery stops once it is gone."""
    hooks.subscriptions[("agent:reader", HOOK, "{}")] = sub = _subscription()
    return sub


async def test_a_delivery_is_signed_and_its_id_is_not_the_event_id() -> None:
    gateway, clock, receiver = FakeGateway(), Clock(), Receiver(204)
    note = gateway.add_note()
    hooks = webhooks(gateway, receiver, clock)
    hooks.subscriptions[("agent:reader", HOOK, "{}")] = sub = _subscription()
    assert await hooks.run_once() == 1
    ((url, body, headers),) = receiver.posts
    expected = hmac.new(
        KEY,
        f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body,
        hashlib.sha256,
    ).digest()
    assert (
        url == HOOK and headers["webhook-signature"] == "v1," + base64.b64encode(expected).decode()
    )
    assert headers["webhook-id"].startswith("msg_") and note["id"] not in headers["webhook-id"]
    assert headers["x-mcp-subscription-id"] == "sub_1"
    assert json.loads(body) == {
        "eventId": note["id"],
        "name": "nm.note",
        "timestamp": note["at"],
        "data": note,
        "cursor": note["cursor"],
    }
    assert sub.cursor == note["cursor"]


async def test_an_acknowledged_delivery_is_never_recorded_as_a_run() -> None:
    gateway, clock = FakeGateway(), Clock()
    note = gateway.add_note()
    hooks = webhooks(gateway, Receiver(204), clock)
    assert await hooks.deliver(_held(hooks), note) == "acknowledged"
    ((_, noted, _, route, outcome, attempt),) = gateway.deliveries
    assert (noted, route, outcome, attempt) == (note["id"], "route:dots", "acknowledged", 1)


async def test_a_retry_keeps_the_webhook_id_and_signs_a_fresh_timestamp() -> None:
    gateway, clock, receiver = FakeGateway(), Clock(), Receiver(500, 0, 200)
    note = gateway.add_note()
    hooks = webhooks(gateway, receiver, clock)
    outcome = await hooks.deliver(_held(hooks), note)
    ids = {headers["webhook-id"] for _, _, headers in receiver.posts}
    stamps = [headers["webhook-timestamp"] for _, _, headers in receiver.posts]
    assert outcome == "acknowledged" and len(ids) == 1 and len(set(stamps)) == 3
    assert [d[4] for d in gateway.deliveries] == ["failed", "failed", "acknowledged"]
    assert clock.slept == list(RETRY_DELAYS_S[:3])


async def test_removing_a_webhook_route_stops_delivery_retries() -> None:
    receiver = Receiver(500)

    class RemovedRoute(FakeGateway):
        async def webhook_route(self, principal: str, url: str) -> str | None:
            return None if receiver.posts else await super().webhook_route(principal, url)

    gateway = RemovedRoute()
    hooks = webhooks(gateway, receiver, Clock())
    outcome = await hooks.deliver(_held(hooks), gateway.add_note())
    assert outcome == "abandoned"
    assert len(receiver.posts) == 1


@pytest.mark.parametrize(("statuses", "attempts"), [((410,), 1), ((500, 500, 503, 302), 4)])
async def test_a_final_status_or_the_last_attempt_abandons_the_note(
    statuses: tuple[int, ...], attempts: int
) -> None:
    gateway, clock, receiver = FakeGateway(), Clock(), Receiver(*statuses)
    note = gateway.add_note()
    hooks = webhooks(gateway, receiver, clock)
    outcome = await hooks.deliver(_held(hooks), note)
    assert outcome == "abandoned" and len(receiver.posts) == attempts
    assert gateway.deliveries[-1][4] == "abandoned"


async def test_an_expired_subscription_is_dropped_before_delivery() -> None:
    gateway, clock, receiver = FakeGateway(), Clock(), Receiver()
    gateway.add_note()
    hooks = webhooks(gateway, receiver, clock)
    sub = _subscription()
    sub.refresh_before_ms = NOW_MS
    hooks.subscriptions[("agent:reader", HOOK, "{}")] = sub
    assert await hooks.run_once() == 0 and hooks.subscriptions == {} and receiver.posts == []


def test_a_secret_must_be_whsec_base64_of_24_to_64_bytes() -> None:
    assert secret_key(SECRET) == KEY
    assert secret_key("whsec_" + base64.b64encode(bytes(23)).decode()) is None
    assert secret_key("whsec_" + base64.b64encode(bytes(65)).decode()) is None
    assert secret_key("whsec_!!!!") is None and secret_key(base64.b64encode(KEY).decode()) is None


def test_the_signature_matches_the_standard_webhooks_example() -> None:
    # The published Standard Webhooks test vector.
    key = base64.b64decode("MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
    body = b'{"test": 2432232314}'
    expected = "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="
    assert sign(key, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, body) == expected


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "169.254.1.1", "0.0.0.0"])
def test_loopback_and_link_local_receivers_are_never_dialled(host: str) -> None:
    with pytest.raises(OSError, match="no deliverable address"):
        deliverable_address(host, 443)


def test_a_lan_receiver_is_allowed_because_routes_are_owner_registered() -> None:
    assert deliverable_address("192.168.1.20", 443) == "192.168.1.20"


async def test_events_without_webhooks_serve_no_subscribe_method() -> None:
    server = build_server(FakeGateway(), "agent:reader")
    Events(FakeGateway(), "agent:reader", None).install(server)
    assert server.get_request_handler("events/subscribe") is None
    assert server.get_request_handler("events/poll") is not None
