"""Gateway clocks in milliseconds, ISO 8601 times and durations."""

import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TypeAlias

Clock: TypeAlias = Callable[[], int]
"""A clock returning integer milliseconds."""

DAY_MS = 86_400_000
HOUR_MS = 3_600_000

_DURATION = re.compile(
    r"^P(?:(?P<w>\d+)W)?(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$"
)
_UNIT_MS = {"w": 7 * DAY_MS, "d": DAY_MS, "h": HOUR_MS, "m": 60_000, "s": 1000}
# The years 1 to 9999, which are all that `iso` can format.
_FIRST_MS, _LAST_MS = -62_135_596_800_000, 253_402_300_799_999


def system_clock() -> int:
    """The machine's wall clock."""
    return time.time_ns() // 1_000_000


def monotonic_clock() -> int:
    """The machine's elapsed-time clock, independent of calendar adjustments."""
    return time.monotonic_ns() // 1_000_000


def iso(ms: int) -> str:
    """Format as `2026-11-22T19:04:10Z`, with milliseconds only when there are some."""
    moment = datetime.fromtimestamp(ms / 1000, UTC)
    # glibc's %Y does not pad a year below 1000, so the year is formatted here.
    text = f"{moment.year:04d}-{moment:%m-%dT%H:%M:%S}"
    return text + (f".{ms % 1000:03d}Z" if ms % 1000 else "Z")


def parse_iso(text: str) -> int:
    """Read an RFC 3339 time, or a date as its midnight in UTC, as epoch milliseconds."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return round(moment.timestamp() * 1000)


def parse_duration(text: str) -> int:
    """Read an ISO 8601 duration of weeks, days, hours, minutes and seconds as milliseconds."""
    found = _DURATION.match(text)
    if found is None or text in ("P", "PT") or text.endswith("T"):
        raise ValueError(f"not a duration: {text!r}")
    return sum(int(n) * _UNIT_MS[unit] for unit, n in found.groupdict().items() if n)


def since(text: str, now_ms: int) -> int:
    """Read a duration back from now, or a time, as epoch milliseconds."""
    moment = now_ms - parse_duration(text) if text.startswith("P") else parse_iso(text)
    if not _FIRST_MS <= moment <= _LAST_MS:
        # `iso` cannot format it, and the overflow it raises is not a ValueError.
        raise ValueError(f"out of range: {text!r}")
    return moment


class ObservationClock:
    """Track which committed observations predate a backward clock step.

    Only time and the latest fact revision are needed. Reading the clock never
    appends an event, changes the projection or creates a per-client cursor.
    """

    def __init__(self) -> None:
        self._last: int | None = None
        self._head = 0
        self._invalid_through = 0

    def _advance(self, now: int) -> None:
        if self._last is not None and now < self._last:
            self._invalid_through = self._head
        self._last = now

    def committed(self, at: int, revision: int) -> None:
        self._advance(at)
        self._head = max(self._head, revision)

    def continuous(self, now: int, revision: int) -> bool:
        self._advance(now)
        return revision > self._invalid_through
