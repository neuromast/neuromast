"""Rules: the closed grammar, its timing at the one executor (SP-12), replay and arming checks."""

import operator
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias, cast

from .records import EVIDENCE_ORDER, Fact, Grant, Input, Rule, errors, record_digest
from .times import DAY_MS, HOUR_MS, parse_duration, parse_iso

Step: TypeAlias = Literal["fire", "suppress"] | None
ArmMode: TypeAlias = Literal["grant", "console", "blocked"]

_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "eq": operator.eq,
    "ne": operator.ne,
    "ge": operator.ge,
    "gt": operator.gt,
}
_ATTEST = ("none", "vouched", "signed", "attested")


def check(proposal: Mapping[str, Any], acting: bool) -> list[str]:
    """What is wrong with a proposed rule: its schema, then names its condition and tunables use."""
    found = errors(proposal, "rule.schema.json", "acting_proposal" if acting else "notify_proposal")
    if not found:
        try:
            parse_iso(proposal["expires"])
        except ValueError:
            found.append("expires is an RFC 3339 time")
    if not found and "schedule" in proposal:
        try:
            if parse_duration(proposal["schedule"]["every"]) <= 0:
                found.append("schedule.every is a period longer than zero")
        except ValueError:
            found.append("schedule.every is an ISO 8601 duration")
    if found or "condition" not in proposal:
        return found
    inputs = [item["id"] for item in proposal["inputs"]]
    named = [leaf["id"] for leaf in leaves(proposal["condition"]) if "id" in leaf]
    found += [f"input {i} is not declared" for i in _inputs(proposal["condition"]) - set(inputs)]
    if len(set(inputs)) != len(inputs) or len(set(named)) != len(named):
        found.append("input and condition ids are unique")
    for name in proposal.get("tunable", {}):
        if name.startswith("value:") and name[6:] not in named:
            found.append(f"tunable {name} names no condition leaf")
    return found


def leaves(condition: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Every comparison in a condition, in order."""
    for branch in condition.get("all", condition.get("any", ())):
        yield from leaves(branch)
    if "op" in condition:
        yield condition


def _inputs(condition: Mapping[str, Any]) -> set[str]:
    return {leaf["input"] for leaf in leaves(condition)}


def usable(item: Input, fact: Fact | None, now_ms: int) -> bool:
    """Whether a fact is fresh, young enough, from the approved producer, and of the kind,
    calibration and identity named. Replay and live evaluation both decide by this alone."""
    if fact is None or fact["state"] != "fresh" or fact["kind"] != item["kind"]:
        return False
    if fact["producer"] != item["producer"]:  # SP-20: the approval binds the input producer
        return False
    if now_ms - parse_iso(fact["observed"]) > item["max_age_ms"]:
        return False
    if "cal" in item and fact.get("cal") != item["cal"]:
        return False
    strength = _ATTEST.index(fact.get("attest", "none"))
    return strength >= _ATTEST.index(item.get("attest", "none"))


def holds(
    condition: Mapping[str, Any],
    values: Mapping[str, Any],
    tuned: Mapping[str, float],
    units: Mapping[str, str | None] | None = None,
) -> bool:
    """Evaluate the closed grammar; a comparison on an input with no usable value, or in
    another unit than the one it names, is false."""
    if "all" in condition:
        return all(holds(branch, values, tuned, units) for branch in condition["all"])
    if "any" in condition:
        return any(holds(branch, values, tuned, units) for branch in condition["any"])
    if condition["input"] not in values:
        return False
    if "unit" in condition and (units or {}).get(condition["input"]) != condition["unit"]:
        return False
    value = values[condition["input"]]
    bound = tuned.get(f"value:{condition.get('id')}", condition["value"])
    numbers = all(isinstance(v, int | float) and not isinstance(v, bool) for v in (value, bound))
    if condition["op"] in ("eq", "ne") or numbers:
        return _OPS[condition["op"]](value, bound)
    return False


def input_units(rule: Rule, facts: Mapping[str, Fact]) -> dict[str, str | None]:
    """Each input's unit, by input id, where its fact is known; None for a fact with no unit."""
    return {
        item["id"]: facts[item["id"]].get("unit") for item in rule["inputs"] if item["id"] in facts
    }


def unit_conflict(rule: Rule, latest: Callable[[str], Fact | None]) -> dict[str, Any] | None:
    """The first condition leaf whose unit is not the unit of its input's fresh fact, as a
    refusal's field, value and (when the fact has a unit) bound; None when every named unit
    matches or no fresh fact says the unit yet."""
    refs = {item["id"]: item["ref"] for item in rule["inputs"]}
    for leaf in leaves(rule.get("condition", {})):
        fact = latest(refs[leaf["input"]]) if leaf["input"] in refs else None
        if "unit" not in leaf or fact is None or fact["state"] != "fresh":
            continue
        if fact.get("unit") != leaf["unit"]:
            found: dict[str, Any] = {"field": "condition.unit", "value": leaf["unit"]}
            return found | ({"bound": fact["unit"]} if "unit" in fact else {})
    return None


@dataclass
class Timing:
    """One rule's hold, rearm, cooldown and blanking, stepped at sample and due times."""

    hold_ms: int
    cooldown_ms: int
    after_clear_ms: int
    since: int | None = None
    cleared: int | None = None
    ready: bool = True
    last_fire: int | None = None

    @classmethod
    def of(cls, rule: Rule) -> "Timing":
        """The timing a rule's members, and its tuned values, give."""
        tuned = rule.get("tuned", {})
        return cls(
            int(tuned.get("hold_ms", rule.get("hold_ms", 0))),
            int(tuned.get("cooldown_ms", rule.get("cooldown_ms", 0))),
            rule.get("rearm", {}).get("after_clear_ms", 0),
        )

    def step(self, at: int, true: bool, blanked: bool) -> Step:
        """Advance to `at`: one firing per episode, suppressed in cooldown or blanking."""
        if not true:
            self.since = None
            self.cleared = at if self.cleared is None else self.cleared
            if not self.ready and at - self.cleared >= self.after_clear_ms:
                self.ready = True
            return None
        self.cleared = None
        self.since = at if self.since is None else self.since
        if not self.ready or at - self.since < self.hold_ms:
            return None
        self.ready = False
        cooling = self.last_fire is not None and at - self.last_fire < self.cooldown_ms
        if cooling or blanked:
            return "suppress"
        self.last_fire = at
        return "fire"

    def due(self) -> int | None:
        """When the result can change with no new sample."""
        if self.since is not None and self.ready:
            return self.since + self.hold_ms
        if self.cleared is not None and not self.ready:
            return self.cleared + self.after_clear_ms
        return None


def requires_replay(rule: Mapping[str, Any], action: Mapping[str, Any] | None) -> bool:
    """Section 7.3. A standing approval cannot assume future towards_if readings."""
    then = rule["effect"].get("then")
    if then is None or not any(i["kind"] == "measured" for i in rule["inputs"]):
        return False
    op = then.get("args", {}).get("op")
    site: Mapping[str, Any] = action.get("nm:site", {}) if action else {}
    return not (
        action
        and action.get("nm:type") == "run"
        and isinstance(op, str)
        and op in site.get("qual", {})
        and site.get("direction", {}).get(op) == "towards"
    )


def passed_replay(review: Mapping[str, Any]) -> bool:
    """Check an inhibited report and its gateway journal reference at review and use."""
    raw, rev, entry = review.get("replay"), review.get("replay_rev"), review.get("replay_entry")
    if type(rev) is not int or not 0 < rev < 2**63 or not isinstance(raw, dict):
        return False
    if not isinstance(entry, str) or not re.fullmatch("sha256:[0-9a-f]{64}", entry):
        return False
    if "record" in review and review.get("subject_digest") != record_digest(review["record"]):
        return False
    report = cast(dict[str, Any], raw)
    return (
        not errors(report, "tools/nm_routine.result.json#/properties/replay")
        and report["samples"] > 0
        and report["outputs_inhibited"] is True
        and report["passed"] is True
        and report["would_exceed_budget"] is False
        and parse_iso(report["from"]) <= parse_iso(report["until"])
    )


@dataclass
class Replay:
    """A rule run over history before it may arm."""

    start_ms: int
    end_ms: int
    samples: int = 0
    fired: int = 0
    suppressed: int = 0
    collapsed: int = 0
    fires: list[int] = field(default_factory=list[int])
    usable_inputs: set[str] = field(default_factory=set[str])


def replay(
    rule: Rule,
    history: Mapping[str, Sequence[Fact]],
    start_ms: int,
    end_ms: int,
    blanked: Callable[[int], bool],
    wakes: tuple[int, int],
) -> Replay:
    """Step a rule through its inputs' facts in `[start_ms, end_ms]`; count what wakes would cut."""
    timing = Timing.of(rule)
    by_name = {item["id"]: item for item in rule["inputs"]}
    unordered = (
        (parse_iso(fact["observed"]), item["id"], fact)
        for item in rule["inputs"]
        for fact in history.get(item["ref"], ())
        if start_ms <= parse_iso(fact["observed"]) <= end_ms
    )
    # An invalidation and a replacement can share a timestamp. Preserve journal order.
    events = sorted(unordered, key=lambda event: event[:2])
    latest: dict[str, Fact] = {}
    result = Replay(start_ms, end_ms, samples=len(events))
    condition = rule.get("condition")
    if condition is None:  # a scheduled summary fires on its clock, not on its inputs
        return result

    def advance(at: int) -> None:
        values = current_values(rule, latest, at)
        true = holds(condition, values, rule.get("tuned", {}), input_units(rule, latest))
        step = timing.step(at, true, blanked(at))
        if step == "fire":
            result.fired += 1
            result.fires.append(at)
        elif step == "suppress":
            result.suppressed += 1

    for at, name, fact in events:
        for _ in range(2):  # between samples, at most a rearm and then a hold can fall due
            due = timing.due()
            if due is not None and due < at:
                advance(due)
        latest[name] = fact
        if usable(by_name[name], fact, at):
            result.usable_inputs.add(name)
        advance(at)
    due = timing.due()
    if due is not None and due <= end_ms:
        advance(due)
    if rule["effect"].get("tell", {}).get("level") == "wake" or "then" in rule["effect"]:
        result.collapsed = _over_budget(result.fires, *wakes)
    return result


def current_values(rule: Rule, facts: Mapping[str, Fact], now_ms: int) -> dict[str, Any]:
    """Each input's value where its fact is usable now."""
    return {
        item["id"]: facts[item["id"]]["value"]
        for item in rule["inputs"]
        if item["id"] in facts and usable(item, facts[item["id"]], now_ms)
    }


def _over_budget(fires: Sequence[int], per_hour: int, per_day: int) -> int:
    """How many firings a rolling hourly and daily wake allowance would collapse."""
    kept: list[int] = []
    for at in fires:
        hour = sum(1 for t in kept if at - t < HOUR_MS)
        day = sum(1 for t in kept if at - t < DAY_MS)
        if hour < per_hour and day < per_day:
            kept.append(at)
    return len(fires) - len(kept)


def arm_mode(rule: Rule, grant: Grant, armed: int, now_ms: int) -> tuple[ArmMode, list[str]]:
    """Whether a notification rule arms inside the grant, needs the console, or is blocked."""
    attention = grant["attention"]
    blocked: list[str] = []
    if "condition" in rule:
        if rule.get("hold_ms", 0) < attention["min_hold_ms"]:
            blocked.append(f"hold_ms is below the grant's {attention['min_hold_ms']}")
        if rule.get("cooldown_ms", 0) < attention["min_cooldown_ms"]:
            blocked.append(f"cooldown_ms is below the grant's {attention['min_cooldown_ms']}")
    tell = rule["effect"].get("tell")
    if tell is None:
        blocked.append("an acting rule arms only by a console approval of its digest")
    else:
        route = tell.get("route")
        if tell["level"] != "read" and route not in attention["routes"]:
            blocked.append(f"route {route} is not in the grant")
        if EVIDENCE_ORDER.index(tell["evidence"]) > EVIDENCE_ORDER.index(
            attention["evidence_policy_max"]
        ):
            blocked.append(f"evidence {tell['evidence']} is above the grant's policy")
    if parse_iso(rule["expires"]) > now_ms + attention["max_expiry_s"] * 1000:
        blocked.append("expires is later than the grant allows")
    if armed >= attention["max_rules"]:
        blocked.append(f"the grant allows {attention['max_rules']} armed rules")
    if parse_iso(grant["expires"]) <= now_ms or "revoked" in grant:
        blocked.append("the grant has expired or was revoked")
    if blocked:
        return "blocked", blocked
    console: list[str] = []
    if attention["self_arm"] == "none":
        console.append("the grant does not let this principal arm rules")
    for item in rule["inputs"]:
        if item["kind"] != "measured":
            console.append(f"input {item['id']} is {item['kind']}, not measured")
        if item["ref"] not in attention["inputs"]:
            console.append(f"input {item['ref']} is not in the grant")
    if tell is not None and tell["evidence"] == "crop":
        console.append("a crop needs a watch approval")
    if rule.get("pinned"):  # §5.7: the reserve is the owner's, not the agent's, to spend
        console.append("a pinned rule spends the reserve and needs a watch approval")
    return ("console", console) if console else ("grant", [])
