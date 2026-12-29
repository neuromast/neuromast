"""The read-only nm.note polling extension. Always discard arbitrary device text."""

from typing import Any, Literal, Self
from uuid import uuid4

import mcp
from mcp_types import Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .inbox import Checkpoint, Cursor, Note, NotesWake


class _Call(Request[dict[str, Any], str]):
    """MCP extension method."""


class _Data(BaseModel):
    model_config = ConfigDict(strict=True)
    kind: Note
    id: str = Field(min_length=1, max_length=256)
    journal_rev: int = Field(ge=0)
    cursor: Cursor


class _Event(BaseModel):
    name: Literal["nm.note"]
    eventId: str
    data: _Data


class Page(BaseModel):
    """A validated page. Never advance a consumer on a partial or contradictory reply."""

    model_config = ConfigDict(strict=True)
    resultType: Literal["complete"]
    events: list[_Event] = Field(max_length=25)
    cursor: Cursor
    truncated: bool
    hasMore: bool
    nextPollMs: int = Field(ge=0, le=86_400_000)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        last = -1
        for event in self.events:
            data = event.data
            if (
                data.id != event.eventId
                or data.cursor != f"j{data.journal_rev}"
                or data.journal_rev <= last
            ):
                raise ValueError("invalid note order or identity")
            last = data.journal_rev
        head = int(self.cursor[1:])
        if last > head or (self.hasMore and last != head):
            raise ValueError("inconsistent note page")
        return self

    def checkpoint(self, source: str, after: str | None) -> Checkpoint:
        gap = self.truncated
        if after is not None:
            previous = int(after[1:])
            gap |= previous > int(self.cursor[1:])
            if not gap and self.events and self.events[0].data.journal_rev <= previous:
                raise ValueError("the gateway repeated an earlier event")
        wake = None
        if self.events or gap:
            wake = NotesWake(
                id=uuid4().hex, kinds=[e.data.kind for e in self.events], gap=gap, more=self.hasMore
            )
        return Checkpoint(source=source, cursor=self.cursor, pending=wake)


async def poll_notes(client: mcp.Client, cursor: str | None = None) -> Page:
    params = {
        "name": "nm.note",
        "arguments": {"kinds": ["wake", "blind", "approval_needed", "summary"]},
        "maxEvents": 25,
        "cursor": cursor,
    }
    return await client.session.send_request(_Call(method="events/poll", params=params), Page)
