"""Resolve typed routine inputs and evaluate pinned measured checks."""

import operator
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..contract.args import check_args
from ..contract.canonical import digest
from .records import Fact, Grant, Rule
from .times import parse_iso


def inputs_for(
    routine: Mapping[str, Any], selected: Mapping[str, object], *, worst: bool = False
) -> dict[str, bool | int]:
    """Resolve integer ranges and booleans, defaulting to the checked upper bound in replay."""
    declared: dict[str, dict[str, Any]] = {item["id"]: item for item in routine.get("inputs", [])}
    if len(declared) != len(routine.get("inputs", [])) or selected.keys() - declared.keys():
        raise ValueError("unknown or repeated routine input")
    values: dict[str, bool | int] = {}
    for name, item in declared.items():
        if item["type"] == "boolean":
            value = selected.get(name, worst)
            if type(value) is not bool:
                raise ValueError(name)
        else:
            lower, upper = item.get("min"), item.get("max")
            if type(lower) is not int or type(upper) is not int or lower > upper:
                raise ValueError(name)
            value = selected.get(name, upper if worst else lower)
            if isinstance(value, bool) or not isinstance(value, int) or not lower <= value <= upper:
                raise ValueError(name)
        values[name] = value
    return values


def within_approval(values: Mapping[str, bool | int], approval: Mapping[str, Any]) -> bool:
    """Enforce console limits that narrow the routine's pinned input ranges."""
    ranges: dict[str, dict[str, Any]] = approval.get("tunable", {})
    return all(
        bounds["min"] <= values[name[6:]] <= bounds["max"]
        for name, bounds in ranges.items()
        if name.startswith("value:") and name[6:] in values
    )


def step_args(step: Mapping[str, Any], inputs: Mapping[str, bool | int]) -> dict[str, Any]:
    """Substitute only named, declared inputs in the pinned step."""
    args = step["args"] | {name: inputs[key] for name, key in step.get("args_from", {}).items()}
    return dict(check_args(args))


def producers(routine: Mapping[str, Any]) -> list[dict[str, str]]:
    """The measured sources, including any calibration pinned by a check."""
    return [
        {"ref": step["fact"], "producer": step["producer"]}
        | ({"cal": step["cal"]} if "cal" in step else {})
        for step in routine["steps"]
        if step["do"] == "check"
    ]


def step_cmd(cmd: str, index: int) -> str:
    """Bind the device command to its parent and step index."""
    return f"rt-{digest(cmd.encode())[7:43]}-{index}"


def check_fact(step: Mapping[str, Any], fact: Fact | None, now: int) -> bool:
    """Require a fresh measured fact from the approved producer and calibration."""
    if (
        fact is None
        or fact["state"] != "fresh"
        or fact["kind"] != "measured"
        or fact["producer"] != step["producer"]
        or fact.get("world_text", False)
        or not 0 <= now - parse_iso(fact["observed"]) <= step["max_age_ms"]
        or ("cal" in step and step["cal"] != fact.get("cal"))
    ):
        return False
    return matches(step, fact["value"])


def matches(step: Mapping[str, Any], actual: Any) -> bool:
    """Compare a verified reading with the pinned predicate."""
    expected = step["value"]
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    compare = {
        "lt": operator.lt,
        "le": operator.le,
        "eq": operator.eq,
        "ne": operator.ne,
        "ge": operator.ge,
        "gt": operator.gt,
    }
    try:
        return bool(compare[step["op"]](actual, expected))
    except TypeError:
        return False


@dataclass
class Run:
    """An active routine, advanced by the gateway clock without blocking."""

    record: dict[str, Any]
    inputs: dict[str, bool | int]
    approvals: dict[str, str]
    grant: Grant
    cmd: str
    until_ms: int
    next_ms: int
    rule: Rule | None = None
    occurrence: str | None = None
    index: int = 0
    waiting: str | None = None
    stop_scopes: set[str] = field(default_factory=set[str])

    @property
    def principal(self) -> str:
        return self.grant["principal"]
