"""Answer invalid stdio envelopes without parsing valid MCP frames a second time."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import Context
from typing import TYPE_CHECKING, Any, cast

import mcp_types as types
from anyio.abc import ObjectReceiveStream
from mcp.server.stdio import stdio_server as sdk_stdio
from mcp.shared.message import SessionMessage
from pydantic import ValidationError

from .cancellable_stdin import cancellable_stdin

if TYPE_CHECKING:
    from mcp.shared._context_streams import ContextReceiveStream, ContextSendStream


def _reply(error: ValidationError) -> types.JSONRPCError | None:
    """The SDK reports envelope failures as stream items, before it chooses a protocol era."""
    request_id: types.RequestId | None = None
    code, message = types.INVALID_REQUEST, "Use a JSON-RPC 2.0 request with an ID and method."
    for issue in error.errors(include_context=False, include_url=False):
        if issue["type"] == "json_invalid":
            code, message = types.PARSE_ERROR, "Send one valid JSON message per line."
            break
        # A missing top-level field in the SDK envelope union carries the whole parsed
        # object. A nested field could carry a different ID and must never supply it.
        if issue["type"] != "missing" or len(issue["loc"]) != 2:
            continue
        raw = issue.get("input")
        if not isinstance(raw, dict):
            continue
        frame = cast(dict[str, Any], raw)
        if "result" in frame or "error" in frame:
            return None  # Never answer a response, including a malformed one.
        if "id" not in frame and "method" in frame:
            return None  # Notifications never get replies.
        identifier = frame.get("id")
        if type(identifier) in (str, int):
            request_id = identifier
            if frame.get("jsonrpc") == "2.0" and isinstance(frame.get("method"), str):
                code, message = types.INVALID_PARAMS, "Send named parameters as a JSON object."
        break
    return types.JSONRPCError(
        jsonrpc="2.0", id=request_id, error=types.ErrorData(code=code, message=message)
    )


class _Requests(ObjectReceiveStream[SessionMessage | Exception]):
    def __init__(
        self,
        read: ContextReceiveStream[SessionMessage | Exception],
        write: ContextSendStream[SessionMessage],
    ) -> None:
        self.read = read
        self.write = write

    @property
    def last_context(self) -> Context | None:
        return self.read.last_context

    async def receive(self) -> SessionMessage | Exception:
        while True:
            item = await self.read.receive()
            if not isinstance(item, ValidationError):
                return item
            if reply := _reply(item):
                await self.write.send(SessionMessage(reply))

    async def aclose(self) -> None:
        await self.read.aclose()


@asynccontextmanager
async def stdio_server() -> AsyncGenerator[tuple[_Requests, ContextSendStream[SessionMessage]]]:
    """Keep the SDK's stream ownership, framing, context and single serialized writer."""
    async with cancellable_stdin() as interrupt, sdk_stdio() as (read, write):
        try:
            yield _Requests(read, write), write
        finally:
            interrupt()
