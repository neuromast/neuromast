"""Neuromast: let AI agents sense and act on hardware, within limits the owner holds.

The public API is `observe()`, `Client` and `Options`; errors subclass `NeuromastError`, and a
refusal is a `Refusal` value. The default reads the simulator and cannot act.
"""

__version__ = "0.5.0.dev0"
__all__ = [
    "Client",
    "NeuromastError",
    "Options",
    "Refusal",
    "ServerError",
    "ToolError",
    "__version__",
    "observe",
]

TYPE_CHECKING = False
if TYPE_CHECKING:
    from .client import Client, Options, Refusal, observe
    from .errors import NeuromastError, ServerError, ToolError


def __getattr__(name: str) -> object:
    """Load the API on first use: MicroPython reaches `neuromast.node.core` through this package."""
    if name in ("NeuromastError", "ServerError", "ToolError"):
        from . import errors

        return getattr(errors, name)
    if name in __all__:
        from . import client

        return getattr(client, name)
    raise AttributeError(name)
