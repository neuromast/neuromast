"""One elapsed-time check from the first reading through publication and later polls."""

import json
import sqlite3
import time
from pathlib import Path

from neuromast.gateway.times import Clock, parse_iso

from .schema import Obj

# The two clocks are read separately, in whole milliseconds. Allow scheduling jitter
# without extending any deadline. Larger corrections invalidate the wall timestamps
# that a peer would otherwise use to decide how long to trust a sample.
_CLOCK_SLOP_MS = 50


def boot() -> str | None:
    # Linux changes this value on reboot, including on a Pi without a battery-backed RTC.
    # Keep it private to the local cache. Other hosts still check the elapsed clock.
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None


def elapsed_ms() -> int:
    boot_clock = getattr(time, "CLOCK_BOOTTIME", None)
    if isinstance(boot_clock, int):
        return time.clock_gettime_ns(boot_clock) // 1_000_000
    return time.monotonic_ns() // 1_000_000


def read_pair(wall: Clock) -> tuple[int, int]:
    """Retry once if a scheduling pause could look like a backward clock step."""
    before = elapsed_ms()
    now = wall()
    tick = elapsed_ms()
    if tick - before > _CLOCK_SLOP_MS:
        # Keep the original sample's basis and expiry. Only replace the delayed
        # pair of reads, so a real correction or an expired deadline still wins.
        return wall(), elapsed_ms()
    return now, tick


def _project(basis: Obj, now: int, tick: int) -> int | None:
    """The earliest time expiry must account for, or None on a clock discontinuity."""
    if not basis or basis.get("discontinuity"):
        return None
    elapsed = tick - basis["elapsed"]
    projected = basis["wall"] + elapsed
    if elapsed < 0 or projected > now + _CLOCK_SLOP_MS:
        return None
    return max(now, projected)


def _age(facts: Obj, now: int, projected: int | None) -> list[int]:
    expired: list[int] = []
    for fact in facts.values():
        if fact["state"] != "fresh":
            continue
        until = parse_iso(fact["valid_until"])
        if projected is None or now < parse_iso(fact["observed"]) or projected >= until:
            fact.update(state="unknown", value=None, reason="expired_or_clock_changed")
            expired.append(until)
    return expired


def _fresh(facts: Obj) -> set[str]:
    return {name for name, fact in facts.items() if fact["state"] == "fresh"}


def _load(slot: sqlite3.Row) -> tuple[Obj, Obj]:
    result: Obj = json.loads(slot["last_result"])
    basis: Obj = result.pop("_time", {})
    if basis:
        # Older caches recorded the tick at publication instead of during the cycle.
        basis.setdefault("wall", parse_iso(slot["last_at"]))
        basis.setdefault("known", sorted(_fresh(result.get("facts", {}))))
    return result, basis


class SampleClock:
    """Advance the expiry floor between graph steps, including slow runtime shutdown."""

    def __init__(self) -> None:
        self._basis: Obj = {}

    def age(self, facts: Obj, wall: Clock) -> int:
        now, tick = read_pair(wall)
        if not self._basis:
            self._basis = {"wall": now, "elapsed": tick}
        projected = _project(self._basis, now, tick)
        if projected is None:
            self._basis["discontinuity"] = True
        else:
            self._basis.update(wall=projected, elapsed=tick)
        _age(facts, now, projected)
        return now

    def cache(self, result: Obj, previous: sqlite3.Row | None) -> str:
        """Remember which last-valid steps still have an age on this boot."""
        if not self._basis:
            return json.dumps(result)
        basis: Obj = self._basis | {"boot": boot()}
        known = _fresh(result.get("facts", {}))
        if previous is not None and previous["last_result"]:
            _, prior = _load(previous)
            if (
                prior.get("boot") == basis["boot"]
                and basis["wall"] >= prior.get("floor", 0)
                and _project(prior, basis["wall"], basis["elapsed"]) is not None
            ):
                known.update(prior["known"])
        # At most one name per graph step. Values remain solely in the last-valid store.
        return json.dumps(result | {"_time": basis | {"known": sorted(known)}})


def current(
    db: sqlite3.Connection, slot: sqlite3.Row, now: int, tick: int, *, ready: bool
) -> tuple[Obj, set[str]]:
    """Age the materialized view, never the historical event or the last-valid store.

    The caller holds one short immediate transaction. Write only on a transition, not
    on every watch poll. The original sample remains available through site history.
    """
    result, basis = _load(slot)
    projected = _project(basis, now, tick) if ready and boot() == basis.get("boot") else None
    expired = _age(result.get("facts", {}), now, projected)
    lost_clock = projected is None and bool(basis) and not basis.get("discontinuity")
    if expired or lost_clock:
        if projected is None:
            basis["discontinuity"] = True
        else:
            basis["floor"] = max(expired)
        db.execute(
            "UPDATE slot SET last_result=? WHERE id=1",
            (json.dumps(result | {"_time": basis}),),
        )
    trusted = projected is not None and now >= basis.get("floor", 0)
    return result, set(basis["known"]) if trusted else set()
