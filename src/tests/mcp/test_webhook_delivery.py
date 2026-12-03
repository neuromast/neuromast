"""Webhook delivery survives a malformed receiver and stops when the subscription ends."""

import http.client
from collections.abc import Mapping

import pytest
from fake_gateway import HOOK, FakeGateway

from neuromast.mcp.seam import GatewayError, NoteKind, NotePage
from neuromast.mcp.webhook import RETRY_DELAYS_S, Subscription, Webhooks

pytestmark = pytest.mark.anyio
NOW_MS = 1_800_000_000_000
KEY = ("agent:act", HOOK, "{}")


class Stop(Exception):
    """Ends `Webhooks.run` from the test's sleep."""


def subscribe(hooks: Webhooks, refresh_before_ms: int | None = None) -> Subscription:
    sub = Subscription(
        id="sub_x",
        principal="agent:act",
        route="route:dots",
        url=HOOK,
        key=b"k" * 32,
        kinds=frozenset({"wake"}),
        objective=None,
        cursor="j0",
        refresh_before_ms=refresh_before_ms,
    )
    hooks.subscriptions[KEY] = sub
    return sub


async def no_wait(seconds: float) -> None:
    pass


@pytest.mark.parametrize(
    "error",
    [
        http.client.BadStatusLine("garbage"),
        http.client.LineTooLong("header line"),
        UnicodeError("label too long"),
    ],
)
async def test_a_malformed_reply_is_a_failed_attempt_like_no_reply(error: Exception) -> None:
    gateway = FakeGateway()

    async def post(url: str, body: bytes, headers: Mapping[str, str]) -> int:
        raise error

    hooks = Webhooks(gateway, post, lambda: NOW_MS, no_wait)
    subscribe(hooks)
    note = gateway.add_note()
    assert await hooks.run_once() == 1
    outcomes = [(d[1], d[4]) for d in gateway.deliveries]
    attempts = [(note["id"], "failed")] * len(RETRY_DELAYS_S)
    assert outcomes == [*attempts, (note["id"], "abandoned")]


async def test_one_failed_round_does_not_end_webhook_delivery() -> None:
    class Flaky(FakeGateway):
        failures = 1

        async def notes(
            self,
            principal: str,
            cursor: str | None,
            kinds: frozenset[NoteKind],
            objective: str | None,
            limit: int,
            max_age_ms: int | None,
        ) -> NotePage:
            if self.failures:
                self.failures -= 1
                raise GatewayError("the gateway could not answer")
            return await super().notes(principal, cursor, kinds, objective, limit, max_age_ms)

    gateway, rounds = Flaky(), list[float]()

    async def post(url: str, body: bytes, headers: Mapping[str, str]) -> int:
        return 200

    async def sleep(seconds: float) -> None:
        rounds.append(seconds)
        if len(rounds) == 3:
            raise Stop

    hooks = Webhooks(gateway, post, lambda: NOW_MS, sleep)
    subscribe(hooks)
    note = gateway.add_note()
    with pytest.raises(Stop):
        await hooks.run(every_s=7.0)
    assert [(d[1], d[4]) for d in gateway.deliveries] == [(note["id"], "acknowledged")]


async def test_unsubscribing_stops_the_retries_and_the_rest_of_the_page() -> None:
    gateway, posts = FakeGateway(), list[str]()

    async def post(url: str, body: bytes, headers: Mapping[str, str]) -> int:
        posts.append(headers["webhook-id"])
        hooks.subscriptions.clear()  # the agent unsubscribes while the first attempt fails
        return 503

    hooks = Webhooks(gateway, post, lambda: NOW_MS, no_wait)
    subscribe(hooks)
    for _ in range(3):
        gateway.add_note()
    await hooks.run_once()
    assert len(posts) == 1


async def test_an_expired_subscription_stops_its_retries() -> None:
    gateway, posts, now = FakeGateway(), list[str](), [NOW_MS]

    async def post(url: str, body: bytes, headers: Mapping[str, str]) -> int:
        posts.append(headers["webhook-id"])
        now[0] += 60_000  # the TTL runs out before the next attempt
        return 503

    hooks = Webhooks(gateway, post, lambda: now[0], no_wait)
    subscribe(hooks, refresh_before_ms=NOW_MS + 30_000)
    gateway.add_note()
    gateway.add_note()
    await hooks.run_once()
    assert len(posts) == 1
