"""Deploy reviewed dataflow programs to local edge hosts and dedicated sensor boards."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .runtime import Fleet, initialize
    from .schema import Program, Site

__all__ = ["Fleet", "Program", "Site", "initialize"]


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


def __getattr__(name: str) -> object:
    """Keep command help, discovery and connection formatting independent of the runtime."""
    if name in ("Fleet", "initialize"):
        from . import runtime

        return getattr(runtime, name)
    if name in ("Program", "Site"):
        from . import schema

        return getattr(schema, name)
    raise AttributeError(name)
