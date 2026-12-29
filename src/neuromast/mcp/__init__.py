"""The Neuromast MCP server: eight scoped tools, resources, prompts and the `nm.note` event."""

from typing import TYPE_CHECKING

from .seam import Gateway, GatewayError, NotePage

if TYPE_CHECKING:
    from .server import build_server

__all__ = ["Gateway", "GatewayError", "NotePage", "build_server"]


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


def __getattr__(name: str) -> object:
    """Standalone stdio transports need no gateway tool catalogue."""
    if name == "build_server":
        from .server import build_server

        return build_server
    raise AttributeError(name)
