"""Hold costs shared by gateway reservations and authority checks."""

from collections.abc import Mapping
from typing import Any

HOLD_TYPES = ("switch", "level")


def hold_cost(action: Mapping[str, Any], args: Mapping[str, Any], window_ms: int) -> int:
    """Charge the whole admission for an energised hold and zero for a safe write."""
    if action["nm:type"] not in HOLD_TYPES:
        return int(args.get("for_ms", 0))
    safe = action["nm:safe"]
    return 0 if args == safe or (safe == "off" and args.get("on") is False) else window_ms
