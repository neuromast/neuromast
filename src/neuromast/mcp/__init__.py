"""The Neuromast MCP server: eight scoped tools, resources, prompts and the `nm.note` event."""

from .seam import Gateway, GatewayError, NotePage
from .server import build_server

__all__ = ["Gateway", "GatewayError", "NotePage", "build_server"]
