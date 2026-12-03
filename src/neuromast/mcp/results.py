"""Tool results: structured content with the same JSON as text, and refusals that teach."""

import json
from collections.abc import Mapping
from typing import cast

import mcp_types as types

from neuromast.contract.canonical import Json

from .seam import JsonObject

_REASONS: dict[str, str] = {
    "unsupported": "the thing does not support this",
    "unpaired": "the thing is not paired",
    "auth_failed": "authentication failed",
    "denied": "your grant does not allow this",
    "out_of_range": "a value is outside its limit",
    "bad_unit": "a value has the wrong unit",
    "over_budget": "the budget is spent",
    "stop_latched": "a stop is latched on this domain",
    "expired": "the request or its window has expired",
    "stale_revision": "the thing changed since you read it",
    "command_conflict": "this cmd was already used for a different request",
    "prereq": "a precondition is not met",
    "interlock": "an interlock holds the output off",
    "busy": "the thing is busy",
    "fenced": "an earlier command on this output has no known outcome yet",
    "inhibited": "outputs are inhibited",
    "unavailable": "the thing is unavailable",
    "fault": "the thing reported a fault",
}

_RETRIES: dict[str, str] = {
    "never": "do not send this request again unchanged",
    "new_admission": "send it again with a new cmd",
    "after_local_reset": "a person must reset it at the device first",
    "after_reconcile": (
        "read the earlier command with nm_observe mode=command; the fence lifts once its "
        "outcome is known, and a stop still passes"
    ),
    "after_owner": "ask the owner; only the console can change this",
}


def _text(value: Json) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def _items(value: Json) -> list[str]:
    if isinstance(value, list | tuple):
        return [_text(item) for item in value]
    return [] if value is None else [_text(value)]


_SHARED_ACCOUNT = (
    "it runs under the server's own account, so it refuses every agent pulse",
    "the owner runs the authority service under its own account, as "
    "neuromast/gateway/README.md shows, and serves with --gateway; "
    "dry runs and stops still reach the node",
)
"""What the authority says when it shares the gateway's account (SP-24), as under --sim."""
_DRY_REPLY_LOST = (
    "the node's reply to this dry run was lost",
    "a dry run never acts, so nothing moved; run the dry run again after {after} ms",
)
_NO_COMMAND = (
    "no request or dry run with this cmd is recorded",
    "check that the cmd is the one you sent; a call refused for its scope is not recorded",
)


_SERVE_ACT = "this server runs the simulator: serve with --act for the act grant"
"""The next step for a scope the simulator's act grant holds, when the server runs `--sim`."""


def _special(refusal: Mapping[str, Json]) -> tuple[str, str] | None:
    """The why and the next step for a refusal whose reason alone would mislead."""
    reason, field = refusal["reason"], refusal.get("field")
    if (reason, field, refusal["enforcer"]) == ("denied", "authority", "authority"):
        return _SHARED_ACCOUNT
    if (reason, field) == ("unsupported", "cmd"):
        return _NO_COMMAND
    if (reason, field, refusal.get("dry")) == ("fault", "reply", True):
        why, next_step = _DRY_REPLY_LOST
        return why, next_step.format(after=refusal.get("retry_after_ms"))
    return None


def _next_step(refusal: Mapping[str, Json], serve_act: bool) -> str:
    reason, field, unit = refusal["reason"], refusal.get("field"), refusal.get("unit")
    special = _special(refusal)
    if special is not None:
        return special[1]
    if reason == "denied" and field == "scope":
        needed = " or ".join(_items(refusal.get("value")))
        held = ", ".join(_items(refusal.get("bound"))) or "no scope"
        after = _SERVE_ACT if serve_act else _RETRIES["after_owner"]
        return f"this needs scope {needed}; your grant holds {held}. {after[0].upper()}{after[1:]}"
    if reason == "out_of_range":
        return "never resend this value; send a new cmd within the bound"
    if reason == "over_budget":
        return "ask for less or wait for the budget to refill; nm_describe shows what is left"
    if reason == "stale_revision":
        return "read nm_describe what=thing for its boot and rev, then retry with a new cmd"
    if reason == "command_conflict":
        return "use a new cmd"
    if reason == "bad_unit" and unit is not None:
        return f"send {field} in {_text(unit)}"
    if reason == "denied":
        return "read nm_describe what=grant for what you may do; " + _RETRIES["after_owner"]
    if refusal["retry"] == "later":
        return f"retry after {refusal.get('retry_after_ms')} ms"
    return _RETRIES[_text(refusal["retry"])]


def explain(refusal: Mapping[str, Json], serve_act: bool = False) -> str:
    """One plain sentence: who refused, why, the field, value and bound, and the next step.
    `serve_act` is set for a scope refusal that serving the simulator with `--act` would lift."""
    special = _special(refusal)
    why = special[0] if special else _REASONS[_text(refusal["reason"])]
    words = [f"Refused by {refusal['enforcer']}: {why}."]
    unit = f" {refusal['unit']}" if "unit" in refusal else ""
    # The why already names a scope, a latched domain, a cmd or the authority's account.
    named = special is not None or refusal["reason"] == "stop_latched"
    if "field" in refusal and "value" in refusal and refusal.get("field") != "scope":
        words.append(f"You sent {refusal['field']} = {_text(refusal['value'])}{unit}.")
    if "bound" in refusal and refusal.get("field") != "scope":
        words.append(f"The bound is {_text(refusal['bound'])}{unit}.")
    elif "field" in refusal and "value" not in refusal and not named:
        words.append(f"The field is {refusal['field']}.")
    if "native" in refusal:
        native = refusal["native"]
        if isinstance(native, Mapping):
            words.append(f"Native code {native.get('code')}; its text is data.")
    words.append(f"Next: {_next_step(refusal, serve_act)}.")
    return " ".join(words)


def _bound(name: str, spec: Mapping[str, Json]) -> str:
    """One argument's bound from the installed description, such as `for_ms 1 to 500 ms`."""
    if "enum" in spec:
        return f"{name} one of {', '.join(_items(spec['enum']))}"
    if spec.get("type") == "boolean":
        return f"{name} true or false"
    low, high, unit = spec.get("minimum"), spec.get("maximum"), spec.get("unit")
    if low is None and high is None:
        return name
    if low is None:
        span = f"at most {high}"
    elif high is None:
        span = f"at least {low}"
    else:
        span = f"{low} to {high}"
    return f"{name} {span}" + (f" {unit}" if unit else "")


def limits(structured: Mapping[str, Json]) -> str | None:
    """`nm_describe what=thing`: each output's limits from the installed description and the
    starts left on the caller's grant, so a request can keep inside them before it is sent."""
    thing, left = structured.get("thing"), structured.get("left")
    if not isinstance(thing, Mapping) or not isinstance(thing.get("actions"), Mapping):
        return None
    starts: dict[str, Json] = {}
    if isinstance(left, Mapping) and isinstance(left.get("effects"), list):
        for effect in cast(list[Json], left["effects"]):
            if isinstance(effect, Mapping):
                starts[_text(effect.get("target"))] = effect.get("starts_left")
    lines: list[str] = []
    for ref, action in cast(Mapping[str, Json], thing["actions"]).items():
        if not isinstance(action, Mapping):
            continue
        parts: list[str] = []
        args = action.get("input")
        if isinstance(args, Mapping) and isinstance(args.get("properties"), Mapping):
            for name, spec in cast(Mapping[str, Json], args["properties"]).items():
                if isinstance(spec, Mapping):
                    parts.append(_bound(name, cast(Mapping[str, Json], spec)))
        caps = action.get("nm:limits")
        if isinstance(caps, Mapping) and caps:
            parts.append(", ".join(f"{key} {value}" for key, value in caps.items()))
        line = f"{ref}: {'; '.join(parts)}." if parts else f"{ref}."
        site = action.get("nm:site")
        if isinstance(site, Mapping) and isinstance(enforcer := site.get("enforcer"), str):
            line += f" Enforced by {enforcer}."
        remaining = starts.get(f"{thing.get('id')}/{ref}")
        if remaining is not None:
            line += f" Your grant has {remaining} starts left today."
        elif isinstance(left, Mapping):
            line += " This output is not in your grant."
        lines.append(line)
    if not lines:
        return None
    return "Limits from the installed description. " + " ".join(lines)


def _blocks(structured: JsonObject) -> list[types.ContentBlock]:
    return [types.TextContent(type="text", text=json.dumps(structured, ensure_ascii=False))]


def tool_result(structured: JsonObject, serve_act: bool = False) -> types.CallToolResult:
    """A result: the structured content, the same JSON as text, and a hint for a refusal or an
    unknown outcome. A refusal is a tool execution error, not a protocol error."""
    blocks = _blocks(structured)
    refused = structured.get("refused")
    if isinstance(refused, Mapping):
        blocks.append(types.TextContent(type="text", text=explain(refused, serve_act)))
    elif structured.get("state") == "unknown":
        cmd = structured.get("cmd")
        blocks.append(
            types.TextContent(
                type="text",
                text=f"Outcome unknown: the reply was lost. Do not send cmd {cmd} again; "
                f"read nm_observe mode=command with cmd {cmd}.",
            )
        )
    elif (bounds := limits(structured)) is not None:
        blocks.append(types.TextContent(type="text", text=bounds))
    return types.CallToolResult(
        content=blocks, structured_content=dict(structured), is_error=refused is not None
    )


def problem_result(text: str) -> types.CallToolResult:
    """A tool execution error with no valid structured content."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)
