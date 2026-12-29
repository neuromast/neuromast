"""SP-30 at every push: the channel shim and webhooks push only what the gateway calls deliverable.

Simulated only: the real gateway core behind the real seam adapter.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from fake_gateway import HOOK, FakeGateway

from neuromast.contract.canonical import Json
from neuromast.mcp.channel import ChannelShim
from neuromast.mcp.webhook import Subscription, Webhooks
from neuromast.wiring import Local, Opened
from tests.gateway.rig import AGENT, Rig, record, regrant
from tests.gateway.test_attention import ROUTE, flicker, quick, watch

pytestmark = pytest.mark.anyio


def unisolated() -> dict[str, Any]:
    """The act grant without purchase isolation, with the timing floors lowered."""
    floors = {"min_hold_ms": 0, "min_cooldown_ms": 0, "min_blanking_ms": 0}
    return regrant(record("grant.json") | {"purchase_isolated": False}, **floors)


@pytest.fixture
def rigged(tmp_path: Path) -> Iterator[tuple[Local, Rig]]:
    """The seam adapter over a gateway rig, and that rig, to change on the gateway's thread."""
    rigs: list[Rig] = []

    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)  # closed by the adapter, on the thread that opened it
        rigs.append(rig)
        return rig.gateway, rig.close

    local = Local(opener, {})
    yield local, rigs[0]
    local.close()


class Session:
    def __init__(self) -> None:
        self.pushed: list[dict[str, Json]] = []

    async def notify(self, method: str, params: dict[str, Json]) -> None:
        self.pushed.append(params)


async def deliveries(local: Local) -> list[Any]:
    return await local.call(lambda core: list(core.journal.entries(kinds=("delivery",))))


async def test_a_wake_is_not_pushed_once_the_owner_withdraws_purchase_isolation(
    rigged: tuple[Local, Rig],
) -> None:
    local, rig = rigged
    await local.call(lambda _: (quick(rig), watch(rig)))
    session = Session()
    shim = ChannelShim(local, AGENT, session.notify)
    await shim.push_once()  # from now, as `serve` starts it
    (wake,) = await local.call(lambda _: flicker(rig, 1))
    await local.call(lambda _: rig.service.put_grant(unisolated()))
    assert await local.deliverable(AGENT, wake["id"]) is False
    assert await shim.push_once() == 1
    assert session.pushed == [] and await deliveries(local) == []
    assert await shim.push_once() == 0  # the cursor moved past it
    # Polling still reads it (SP-10).
    before = f"j{wake['journal_rev'] - 1}"
    page = await local.notes(AGENT, before, frozenset({"wake"}), None, 9, None)
    assert [n["id"] for n in page.notes] == [wake["id"]]


async def test_a_scheduled_summary_is_not_pushed_to_a_principal_never_isolated(
    rigged: tuple[Local, Rig],
) -> None:
    local, rig = rigged
    tell = {"tell": {"level": "summary", "route": "route:claude-code", "evidence": "summary"}}

    def arm() -> None:
        rig.service.put_grant(unisolated())
        watch(rig, condition=None, schedule={"every": "PT1H"}, effect=tell)

    await local.call(lambda _: arm())
    session = Session()
    shim = ChannelShim(local, AGENT, session.notify)
    await shim.push_once()

    def due() -> list[Any]:
        rig.advance(3_600_000)
        return rig.gateway.tick()

    (summary,) = await local.call(lambda _: due())
    assert summary["origin"] == "schedule"
    assert await shim.push_once() == 1
    assert session.pushed == [] and await deliveries(local) == []


async def test_periodic_status_reaches_only_the_registered_primary_webhook(
    rigged: tuple[Local, Rig],
) -> None:
    """A second allowed route and a channel cannot carry the owner's webhook status."""
    local, rig = rigged
    secondary = "route:secondary"

    def schedule() -> None:
        registered = record("describe-routes.json")["routes"][0] | {"delivery": "webhook"}
        rig.service.register_route(registered | {"webhook_url": HOOK})
        rig.service.register_route(registered | {"id": secondary, "webhook_url": HOOK + "/other"})
        quick(rig, status_every_s=1, routes=[ROUTE, secondary])
        rig.gateway.tick()

    await local.call(lambda _: schedule())
    session = Session()
    shim = ChannelShim(local, AGENT, session.notify)
    await shim.push_once()
    await local.call(lambda core: (rig.advance(1000), core.tick()))
    posts: list[str] = []

    async def post(url: str, body: bytes, headers: Any) -> int:
        posts.append(url)
        return 200

    async def sleep(seconds: float) -> None:
        pass

    hooks = Webhooks(local, post, lambda: 1_800_000_000_000, sleep)
    for destination, url in (
        (secondary, HOOK + "/other"),
        (ROUTE, HOOK + "/unknown"),
        (ROUTE, HOOK),
    ):
        hooks.subscriptions[(AGENT, url, "{}")] = Subscription(
            id="sub-" + destination,
            principal=AGENT,
            route=destination,
            url=url,
            key=b"k" * 32,
            kinds=frozenset({"summary"}),
            objective=None,
            cursor="j0",
            refresh_before_ms=None,
        )
    await hooks.run_once()
    assert posts == [HOOK]
    assert await shim.push_once() == 1
    assert session.pushed == []
    page = await local.notes(AGENT, "j0", frozenset({"summary"}), None, 10, None)
    assert len(page.notes) == 1 and page.notes[0]["origin"] == "schedule"


async def test_a_deliverable_note_is_still_pushed_and_journalled_as_written() -> None:
    gateway, session = FakeGateway(), Session()
    shim = ChannelShim(gateway, "agent:act", session.notify)
    await shim.push_once()
    held, sent = gateway.add_note(), gateway.add_note()
    gateway.withheld.add(held["id"])
    assert await shim.push_once() == 2
    assert [p["meta"]["note"] for p in session.pushed if isinstance(p["meta"], dict)] == [
        sent["id"]
    ]
    assert [(d[1], d[4]) for d in gateway.deliveries] == [(sent["id"], "written")]
    assert shim.cursor == f"j{gateway.rev}"


async def test_a_webhook_attempt_waits_for_the_gateway_to_call_the_note_deliverable() -> None:
    gateway, posts = FakeGateway(), list[str]()

    async def post(url: str, body: bytes, headers: Any) -> int:
        posts.append(headers["webhook-id"])
        gateway.withheld.add(note["id"])  # withdrawn after the first failed attempt
        return 503

    async def sleep(seconds: float) -> None:
        pass

    hooks = Webhooks(gateway, post, lambda: 1_800_000_000_000, sleep)
    note = gateway.add_note()
    sub = Subscription(
        id="sub_x",
        principal="agent:act",
        route="route:dots",
        url=HOOK,
        key=b"k" * 32,
        kinds=frozenset({"wake"}),
        objective=None,
        cursor="j0",
        refresh_before_ms=None,
    )
    hooks.subscriptions[("agent:act", HOOK, "{}")] = sub
    assert await hooks.deliver(sub, note) == "abandoned"
    assert len(posts) == 1
    assert [d[4] for d in gateway.deliveries] == ["failed", "abandoned"]
    # A note the gateway withholds from the start is never posted.
    withheld = gateway.add_note()
    gateway.withheld.add(withheld["id"])
    with anyio.fail_after(1):
        await hooks.run_once()
    assert len(posts) == 1 and sub.cursor == f"j{gateway.rev}"
