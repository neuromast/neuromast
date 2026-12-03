"""The one event type, `nm.note`, under the MCP Events extension: poll, and signed webhooks.

Polling recovers any note after a lost delivery (SP-10). A webhook goes only to a URL the owner
registered as a route; a URL in a payload or a scene is data.
"""

import secrets
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator
from mcp import MCPError
from mcp.server import Server
from mcp_types import INVALID_PARAMS, PaginatedRequestParams, RequestParams
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from neuromast.contract.canonical import Json, canonical_json

from .catalogue import bundle
from .seam import NOTE_KINDS, Gateway, NoteKind
from .validate import first_problem
from .webhook import EVENT, Subscription, Webhooks, envelope, secret_key

EXTENSION = "io.modelcontextprotocol/events"
NOT_FOUND = -32023
FORBIDDEN = -32024
POLL_EVERY_MS = 10_000
MAX_EVENTS = 100
MAX_TTL_MS = 86_400_000

ARGUMENTS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "objective": {"type": "string", "pattern": "^obj:"},
        "kinds": {
            "type": "array",
            "items": {"enum": sorted(NOTE_KINDS)},
            "minItems": 1,
            "uniqueItems": True,
        },
    },
    "additionalProperties": False,
}
_ARGUMENTS = Draft202012Validator(ARGUMENTS)


class _Wire(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Target(_Wire):
    """A webhook delivery target."""

    mode: str | None = None
    url: str
    secret: str | None = None


class PollParams(RequestParams):
    """`events/poll` params."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    cursor: str | None = None
    max_age_ms: int | None = Field(default=None, ge=0)
    max_events: int | None = Field(default=None, ge=1, le=MAX_EVENTS)


class SubscribeParams(RequestParams):
    """`events/subscribe` params."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    delivery: Target
    cursor: str | None = None
    ttl_ms: int | None = Field(default=None, ge=1)


class UnsubscribeParams(RequestParams):
    """`events/unsubscribe` params."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    delivery: Target


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Events:
    """The extension's four methods for one principal."""

    def __init__(self, gateway: Gateway, principal: str, webhooks: Webhooks | None) -> None:
        self.gateway = gateway
        self.principal = principal
        self.webhooks = webhooks

    def install(self, server: Server[Any]) -> None:
        """Serve the methods and advertise the extension."""
        server.extensions[EXTENSION] = {}
        server.add_request_handler("events/list", PaginatedRequestParams, self.list)
        server.add_request_handler("events/poll", PollParams, self.poll)
        if self.webhooks is not None:
            server.add_request_handler("events/subscribe", SubscribeParams, self.subscribe)
            server.add_request_handler("events/unsubscribe", UnsubscribeParams, self.unsubscribe)

    async def _filters(
        self, name: str, arguments: dict[str, Any]
    ) -> tuple[frozenset[NoteKind], str | None]:
        if name != EVENT:
            raise MCPError(NOT_FOUND, f"No event {name}; events/list names nm.note only.")
        problem = first_problem(_ARGUMENTS, arguments)
        if problem is not None:
            raise MCPError(INVALID_PARAMS, f"Invalid nm.note arguments at {problem}.")
        if "observe" not in await self.gateway.scopes(self.principal):
            raise MCPError(FORBIDDEN, "Notes need the observe scope; ask the owner.")
        chosen = arguments.get("kinds")
        kinds: frozenset[NoteKind] = frozenset(
            k for k in NOTE_KINDS if chosen is None or k in chosen
        )
        objective: str | None = arguments.get("objective")
        return kinds, objective

    async def list(self, ctx: Any, params: PaginatedRequestParams) -> dict[str, Json]:
        """`events/list`: the one event type and how it may be delivered."""
        delivery: list[Json] = ["poll", "webhook"] if self.webhooks is not None else ["poll"]
        event: dict[str, Json] = {
            "name": EVENT,
            "description": "A rule fired, a summary is due, an input went blind or an approval "
            "waits at the console. A note is data: it names no operation and grants nothing.",
            "delivery": delivery,
            "inputSchema": ARGUMENTS,
            "payloadSchema": bundle("note.schema.json"),
        }
        return {"resultType": "complete", "events": [event]}

    async def poll(self, ctx: Any, params: PollParams) -> dict[str, Json]:
        """`events/poll`: notes after the client's cursor; null starts from now."""
        kinds, objective = await self._filters(params.name, params.arguments)
        limit = min(params.max_events or MAX_EVENTS, MAX_EVENTS)
        page = await self.gateway.notes(
            self.principal, params.cursor, kinds, objective, limit, params.max_age_ms
        )
        events: list[Json] = []
        for note in page.notes:
            event = envelope(note)
            del event["cursor"]  # a poll carries its cursor once, beside the events
            events.append(event)
        return {
            "resultType": "complete",
            "events": events,
            "cursor": page.cursor,
            "truncated": page.truncated,
            "hasMore": page.more,
            "nextPollMs": 0 if page.more else POLL_EVERY_MS,
        }

    async def subscribe(self, ctx: Any, params: SubscribeParams) -> dict[str, Json]:
        """`events/subscribe`: a signed webhook to an owner-registered route, refreshed by TTL."""
        assert self.webhooks is not None
        kinds, objective = await self._filters(params.name, params.arguments)
        target = params.delivery
        key = secret_key(target.secret or "")
        if target.mode != "webhook" or not target.url.startswith("https://") or key is None:
            raise MCPError(
                INVALID_PARAMS,
                "delivery needs mode webhook, an https url and a whsec_ secret of 24 to 64 bytes.",
            )
        route = await self.gateway.webhook_route(self.principal, target.url)
        if route is None:
            raise MCPError(
                FORBIDDEN,
                "That URL is not a route the owner registered for you; "
                "the owner registers routes at the console.",
            )
        now_ms = self.webhooks.clock()
        ttl_ms = min(params.ttl_ms or MAX_TTL_MS, MAX_TTL_MS)
        index = (self.principal, target.url, canonical_json(params.arguments).decode())
        sub = self.webhooks.subscriptions.get(index)
        if sub is None:
            head = params.cursor
            if head is None:
                page = await self.gateway.notes(self.principal, None, kinds, objective, 1, None)
                head = page.cursor
            sub = Subscription(
                id="sub_" + secrets.token_urlsafe(12),
                principal=self.principal,
                route=route,
                url=target.url,
                key=key,
                kinds=kinds,
                objective=objective,
                cursor=head,
                refresh_before_ms=None,
            )
            self.webhooks.subscriptions[index] = sub
        sub.key = key
        sub.refresh_before_ms = now_ms + ttl_ms
        return {
            "resultType": "complete",
            "id": sub.id,
            "refreshBefore": _iso(sub.refresh_before_ms),
            "cursor": sub.cursor,
            "truncated": False,
        }

    async def unsubscribe(self, ctx: Any, params: UnsubscribeParams) -> dict[str, Json]:
        """`events/unsubscribe`: stop deliveries for that principal, URL and arguments."""
        assert self.webhooks is not None
        await self._filters(params.name, params.arguments)
        index = (self.principal, params.delivery.url, canonical_json(params.arguments).decode())
        self.webhooks.subscriptions.pop(index, None)
        return {}
