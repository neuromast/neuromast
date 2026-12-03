"""Routine progression and independently read evidence owned by the authority."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from ..contract.messages import Result
from ..contract.ticks import diff
from .driver_host import Session
from .records import errors
from .routines import matches
from .times import Clock


@dataclass
class RoutineProgress:
    """The authority's active intent, using its own monotonic clock."""

    cmd: str
    principal: str
    route: tuple[str, str]
    record: dict[str, Any]
    inputs: dict[str, bool | int]
    approvals: dict[str, str]
    rule: dict[str, Any] | None
    until: int
    step: int = 0
    wait_until: int | None = None
    prior_until: int = 0
    next_call_at: int | None = None
    prior_write: tuple[str, str, str] | None = None
    boots: dict[str, str] = field(default_factory=dict[str, str])


class RoutineEvidence:
    """Routine checks read on a session owned by the authority, with no gateway assertions."""

    def __init__(
        self,
        source: Callable[[str], Session | None],
        thing: Callable[[str], dict[str, Any] | None],
        monotonic: Clock,
    ) -> None:
        self.source = source
        self.thing = thing
        self.monotonic = monotonic
        self._samples: dict[str, tuple[str, int]] = {}

    def sample(self, step: Mapping[str, Any]) -> bool:
        """Check a fresh, matching sample on the authority's own transport."""
        thing, _, ref = str(step["producer"]).rpartition("/")
        session = self.source(thing)
        installed = self.thing(thing)
        prop = installed["properties"].get(ref) if installed is not None else None
        if session is None or prop is None or prop.get("nm:kind") != "measured":
            return False
        site = prop["nm:site"]
        if step["fact"] not in (step["producer"], f"{site['subject']}/{ref}"):
            return False
        if step.get("cal", "none") != site.get("cal", "none"):
            return False
        boot = session.boot
        max_age = int(step["max_age_ms"])
        sent = self.monotonic()
        try:
            reply = session.call("read", {"refs": [ref]})
        except OSError:
            return False
        if (
            not isinstance(reply, Result)
            or self.monotonic() - sent > max_age
            or errors(reply.result, "methods.schema.json", "samples")
            or not boot
            or reply.result["boot"] != boot
        ):
            return False
        sample: Mapping[str, Any] = reply.result
        seq = int(sample["seq"])
        if (prior := self._samples.get(thing)) is not None and prior[0] == boot and seq <= prior[1]:
            return False
        self._samples[thing] = (boot, seq)
        items = sample["pack"]
        if (
            len(items) != 1
            or items[0]["n"] != ref
            or any(sample.get(name) for name in ("claims", "captures", "unknown"))
        ):
            return False
        actual = next(items[0][key] for key in ("v", "vb", "vs") if key in items[0])
        if isinstance(actual, str) and actual not in prop.get("enum", ()):
            return False
        return matches(step, actual) and self._fresh_tick(
            session, boot, int(sample["tick"]), sent, max_age
        )

    def _fresh_tick(
        self, session: Session, boot: str, tick: int, read_sent: int, max_age: int
    ) -> bool:
        # A new sequence and a quick reply can still carry an old acquisition.
        # Compare ticks on the same boot and include the health round trip in the age bound.
        sent = self.monotonic()
        try:
            reply = session.call("health", {})
        except OSError:
            return False
        if (
            not isinstance(reply, Result)
            or errors(reply.result, "methods.schema.json", "health.result")
            or reply.result["boot"] != boot
            or session.boot != boot
        ):
            return False
        now = self.monotonic()
        age = diff(cast(int, reply.result["tick"]), tick)
        # Use the same drift margin as the authority's conversion in DC-30.
        age_bound = age + (age + 99) // 100 + (now - sent)
        return now - read_sent <= max_age and age >= 0 and age_bound <= max_age

    def completed(self, write: tuple[str, str, str]) -> bool | None:
        """Verify prior completion when the authority owns that output's transport."""
        thing, cmd, boot = write
        session = self.source(thing)
        if session is None:
            return None
        reply = session.call("read", {"cmd": cmd})
        return (
            session.boot == boot
            and isinstance(reply, Result)
            and not errors(reply.result, "methods.schema.json", "command")
            and reply.result["cmd"] == cmd
            and reply.result["state"] == "completed"
        )

    def stopped(self, scope: str) -> bool:
        """Read the device latch before allowing a step after a stop."""
        thing, _, domain = scope.rpartition("/")
        session = self.source(thing)
        reply = session.call("health", {}) if session is not None else None
        return (
            session is not None
            and isinstance(reply, Result)
            and not errors(reply.result, "methods.schema.json", "health.result")
            and reply.result["boot"] == session.boot
            and domain in cast(list[str], reply.result.get("latched", []))
        )
