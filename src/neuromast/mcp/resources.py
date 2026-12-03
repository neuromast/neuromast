"""Resources: the same bytes as the read tools, by `neuromast://` URI (spec section 5.1)."""

from typing import cast
from urllib.parse import parse_qs, unquote, urlsplit

import mcp_types as types
from mcp import MCPError
from mcp_types import INVALID_PARAMS

from neuromast.contract.canonical import Json
from neuromast.contract.messages import REFUSED

from .seam import JsonObject
from .tools import Tools

RESOURCE_NOT_FOUND = -32002
JSON = "application/json"

STATIC = (
    types.Resource(
        uri="neuromast://world",
        name="world",
        title="The world state",
        description="Every fact you may read, with its cursor: nm_observe mode=snapshot.",
        mime_type=JSON,
    ),
    types.Resource(
        uri="neuromast://grant",
        name="grant",
        title="Your grant",
        description="Your scopes, attention limits and effects: nm_describe what=grant.",
        mime_type=JSON,
    ),
)

TEMPLATES = (
    types.ResourceTemplate(
        uri_template="neuromast://subject/{id}",
        name="subject",
        title="One subject's facts",
        description="The facts of one subject: nm_observe mode=snapshot with subject.",
        mime_type=JSON,
    ),
    types.ResourceTemplate(
        uri_template="neuromast://thing/{id}",
        name="thing",
        title="One thing",
        description="A thing's installed description and live state: nm_describe what=thing.",
        mime_type=JSON,
    ),
    types.ResourceTemplate(
        uri_template="neuromast://objective/{id}",
        name="objective",
        title="One objective",
        description="An objective, its rules and their state: nm_describe what=objective.",
        mime_type=JSON,
    ),
    types.ResourceTemplate(
        uri_template="neuromast://recipe/{id}",
        name="recipe",
        title="One recipe",
        description="Parts, pins, calibration and permitted effects, as data: what=recipe.",
        mime_type=JSON,
    ),
    types.ResourceTemplate(
        uri_template="neuromast://log{?cursor}",
        name="log",
        title="Receipts and notes",
        description="nm_observe mode=log after the cursor, or over the last day without one.",
        mime_type=JSON,
    ),
)


def tool_call(uri: str) -> tuple[str, JsonObject] | None:
    """The read-tool call whose result a resource URI returns, or None for an unknown URI."""
    parts = urlsplit(uri)
    key = unquote(parts.path.removeprefix("/"))
    if parts.scheme != "neuromast" or "/" in key:
        return None
    if parts.netloc == "log" and not key:
        cursors = parse_qs(parts.query).get("cursor")
        window: JsonObject = {"cursor": cursors[0]} if cursors else {"since": "P1D"}
        return "nm_observe", {"mode": "log", **window}
    if parts.query:
        return None
    if not key:
        static: dict[str, tuple[str, JsonObject]] = {
            "world": ("nm_observe", {"mode": "snapshot"}),
            "grant": ("nm_describe", {"what": "grant"}),
        }
        return static.get(parts.netloc)
    if parts.netloc == "subject":
        return "nm_observe", {"mode": "snapshot", "subject": key}
    if parts.netloc in ("thing", "objective", "recipe"):
        return "nm_describe", {"what": parts.netloc, "id": key}
    return None


class Resources:
    """Resources for one principal; they need the observe scope, like the read tools."""

    def __init__(self, tools: Tools) -> None:
        self.tools = tools

    async def visible(self) -> bool:
        """Whether the principal may read any resource."""
        return "observe" in await self.tools.gateway.scopes(self.tools.principal)

    async def read(self, uri: str) -> types.ReadResourceResult:
        """Read through the same path as the tool, so the bytes are the tool's text."""
        call = tool_call(uri)
        if call is None:
            raise MCPError(RESOURCE_NOT_FOUND, f"No resource {uri}; resources/list names them.")
        result = await self.tools.call(*call)
        first = result.content[0]
        text = first.text if isinstance(first, types.TextContent) else ""
        if result.is_error:
            structured = cast(dict[str, Json] | None, result.structured_content)
            refused = structured.get("refused") if structured is not None else None
            raise MCPError(REFUSED if refused else INVALID_PARAMS, text, refused)
        contents: list[types.TextResourceContents | types.BlobResourceContents] = [
            types.TextResourceContents(uri=uri, mime_type=JSON, text=text)
        ]
        return types.ReadResourceResult(contents=contents)
