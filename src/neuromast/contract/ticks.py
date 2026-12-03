"""Arithmetic on `tick`, an unsigned 32-bit count of milliseconds that wraps."""

TICK_MOD = 1 << 32


def wrap(ms: int) -> int:
    """Reduce a count of milliseconds to the tick the wire carries."""
    return ms % TICK_MOD


def diff(a: int, b: int) -> int:
    """Return `a - b` modulo 2^32, read as signed."""
    return (a - b + (TICK_MOD >> 1)) % TICK_MOD - (TICK_MOD >> 1)
