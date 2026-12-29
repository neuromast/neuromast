"""The one seam between the MCP server and the gateway: everything the server asks of it, typed.

The gateway owns meaning. It authorises every call again (SP-14), journals it and writes the
receipts; the MCP server only lists, validates, gates by scope and shapes results.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypeAlias

from neuromast.contract.canonical import Json

JsonObject: TypeAlias = Mapping[str, Json]
Scope: TypeAlias = Literal["observe", "evidence", "watch", "act", "stop", "setup", "build"]
NoteKind: TypeAlias = Literal["wake", "summary", "blind", "approval_needed", "synthetic"]
Delivery: TypeAlias = Literal["written", "acknowledged", "failed", "abandoned"]
"""One delivery attempt: `written` reached a transport that never acknowledges (a Claude Code
channel); `acknowledged` is a receiver's 2xx. Neither shows that a model run saw the note."""

NOTE_KINDS: frozenset[NoteKind] = frozenset(
    ("wake", "summary", "blind", "approval_needed", "synthetic")
)


class GatewayError(Exception):
    """The gateway could not answer; the message is safe to show to the agent."""


@dataclass(frozen=True)
class NotePage:
    """`nm.note` records after a cursor, oldest first, and the cursor to ask from next."""

    notes: Sequence[JsonObject]
    cursor: str
    truncated: bool = False
    more: bool = False


class Gateway(Protocol):
    """What the MCP server needs. Each tool method returns that tool's `structuredContent`."""

    async def authenticate(self, token: str) -> str | None:
        """The principal a local stdio entry's token names, or None."""
        ...

    async def scopes(self, principal: str) -> frozenset[Scope]:
        """The scopes of the principal's current grant; empty once revoked or expired."""
        ...

    async def describe(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_describe`: a pure read."""
        ...

    async def observe(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_observe`: a pure read of facts, notes, receipts and one command's outcome."""
        ...

    async def evidence(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_evidence`: release one handle after rechecking authorisation."""
        ...

    async def objective(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_objective`: objectives and notification rules."""
        ...

    def deadline(self, args: JsonObject) -> int | None:
        """The deadline of a request arriving now, on the gateway's monotonic clock: its
        `expires_ms` from this moment, or None without one. It waits for nothing."""
        ...

    async def request(
        self, principal: str, args: JsonObject, deadline_ms: int | None = None
    ) -> JsonObject:
        """`nm_request`: the only route to a physical effect; idempotent by `cmd`.

        `deadline_ms` is the one `deadline` the MCP server took as the call arrived; without
        it, the gateway takes one itself.
        """
        ...

    async def routine(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_routine`: acting rules and routines, never approval."""
        ...

    async def setup(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_setup`: commissioning that changes gateway records only."""
        ...

    async def artifact(self, principal: str, args: JsonObject) -> JsonObject:
        """`nm_artifact`: stage, evaluate and install approved bytes with outputs inhibited."""
        ...

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        """Notes the principal may read after `cursor`; None starts from now with no notes.

        The gateway journals a ledger `retrieval` for each note it returns.
        """
        ...

    async def deliverable(
        self, principal: str, note: str, webhook_route: str | None = None
    ) -> bool:
        """Recheck the live grant, route, subjects and purchase isolation before each push
        (SP-30). A webhook supplies its registered destination. Polling remains separate."""
        ...

    async def webhook_route(self, principal: str, url: str) -> str | None:
        """The owner-registered route whose webhook is `url`, if this principal may use it."""
        ...

    async def record_delivery(
        self,
        principal: str,
        note: str,
        delivery: str,
        route: str | None,
        outcome: Delivery,
        attempt: int,
    ) -> None:
        """Journal one delivery attempt (a ledger `delivery` fact); None is the stdio route."""
        ...
