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
    "this lookup found no receipt for the cmd",
    "if this was a stop, use the local stop immediately. Check the original cmd and gateway. "
    "An early scope check can reject a request before logging. A stop refusal can have a "
    "receipt. Do not resend an uncertain request",
)
_STOP_UNCONFIRMED = (
    "The remote stop has not confirmed a safe state. "
    "Use the local stop immediately and verify the equipment locally."
)


_SERVE_ACT = "this server runs the simulator: serve with --act for the act grant"
"""The next step for a scope the simulator's act grant holds, when the server runs `--sim`."""


def _special(refusal: Mapping[str, Json], action: str) -> tuple[str, str] | None:
    """The why and the next step for a refusal whose reason alone would mislead."""
    reason, field = refusal["reason"], refusal.get("field")
    if (reason, field, refusal["enforcer"]) == ("denied", "authority", "authority"):
        return _SHARED_ACCOUNT
    if (reason, field) == ("unsupported", "cmd"):
        return _NO_COMMAND
    if action == "renew" and (
        refusal["retry"] == "new_admission"
        or reason in ("expired", "command_conflict", "stale_revision", "out_of_range")
    ):
        return (
            _REASONS[_text(reason)],
            "check the original hold with nm_observe mode=command or ask the owner. "
            "Only a live hold can be renewed, using its original cmd. "
            "Do not assume its deadline was extended",
        )
    if (reason, field) == ("unsupported", "scope"):
        return (
            "the stop target is not installed on this gateway"
            if refusal["enforcer"] == "gateway"
            else "the device does not support this stop domain",
            "with observe permission, check the device ID in nm_describe and the nm:stop "
            "domain in nm_describe what=thing. Otherwise ask the owner to check them",
        )
    if (reason, field) == ("stale_revision", "digest"):
        if action == "run_routine" or refusal["retry"] == "after_owner":
            return (
                "the requested routine digest has no current installation",
                "ask the owner to check the installed artifact and its approval before any run",
            )
        if action == "retune":
            return (
                "the digest does not match the current rule or routine",
                "read nm_routine action=status with the same id and review its digest. "
                "With observe permission check nm_describe what=approvals for matching "
                "ranges. Otherwise check with the owner before retuning",
            )
        return (
            "the digest does not match the current objective or rule",
            "read nm_objective action=status with the same id and review the new digest. "
            "For a rule, run nm_objective action=test before arming",
        )
    if (reason, field) == ("prereq", "replay"):
        return (
            "this rule has no passing replay for its current digest",
            "run nm_objective action=test with the rule id. Check replay.passed, "
            "replay.arm_mode and the digest before arming",
        )
    if (
        (reason, field) == ("prereq", "health")
        and action in ("arm", "resume")
        and "retry_after_ms" in refusal
    ):
        return (
            "a rule input is blind after a model failure or replacement",
            f"wait {refusal['retry_after_ms']} ms. With observe permission check "
            "nm_observe mode=snapshot. Otherwise ask the owner to check the producer. "
            "Wait for a fresh input before testing the rule again",
        )
    if reason == "out_of_range" and action == "retune":
        return (
            "the proposed tuning is outside the permitted range",
            "read nm_routine action=status for the same id and check the approved range "
            "with the owner before retuning",
        )
    if (reason, field) == ("fault", "journal_integrity"):
        return (
            "the gateway could not verify its journal",
            "use an authorized stop if needed. Preserve the journal and ask the owner to check "
            "its key and restore verified history before restarting",
        )
    if (reason, field) == ("fault", "journal_retention"):
        return (
            "the retained history cannot rule out earlier commands",
            "use an authorized stop if needed. Ask the owner to restore verified history and "
            "reconcile earlier commands before restarting",
        )
    if (reason, field) == ("prereq", "gateway_recovery"):
        return (
            "the gateway is recovering an interrupted hold",
            "check the original cmd and device health. Wait for recovery before a new start",
        )
    if (reason, field) == ("prereq", "restart_supervision"):
        return (
            "this output needs fresh supervision after gateway recovery",
            "ask the owner to inspect the equipment and confirm supervision at the local "
            "console. Read the current boot and rev before a new request",
        )
    if (reason, field) == ("denied", "gateway_generation"):
        return (
            "a later gateway process took over supervision",
            "reconnect to the current gateway and check the original cmd before a new request",
        )
    if (reason, field, refusal.get("dry")) == ("fault", "reply", True):
        why, next_step = _DRY_REPLY_LOST
        return why, next_step.format(after=refusal.get("retry_after_ms"))
    return None


def _next_step(refusal: Mapping[str, Json], serve_act: bool) -> str:
    reason, field, unit = refusal["reason"], refusal.get("field"), refusal.get("unit")
    if reason == "denied" and field == "scope":
        needed = " or ".join(_items(refusal.get("value")))
        if not needed or "bound" not in refusal:
            return "ask the owner to check the target and current permissions"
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


def explain(refusal: Mapping[str, Json], serve_act: bool = False, *, action: str = "") -> str:
    """One plain sentence: who refused, why, the field, value and bound, and the next step.
    `serve_act` is set for a scope refusal that serving the simulator with `--act` would lift."""
    special = _special(refusal, action)
    why = special[0] if special else _REASONS[_text(refusal["reason"])]
    words = [f"Refused by {refusal['enforcer']}: {why}."]
    if action == "stop":
        words.append("Use the local stop immediately.")
    unit = f" {refusal['unit']}" if "unit" in refusal else ""
    # The why already names a scope, a latched domain, a cmd or the authority's account.
    named = special is not None or refusal["reason"] == "stop_latched"
    permission = refusal["reason"] == "denied" and refusal.get("field") == "scope"
    if "field" in refusal and "value" in refusal and not permission:
        words.append(f"You sent {refusal['field']} = {_text(refusal['value'])}{unit}.")
    if "bound" in refusal and not permission:
        words.append(f"The bound is {_text(refusal['bound'])}{unit}.")
    elif "field" in refusal and "value" not in refusal and not named:
        words.append(f"The field is {refusal['field']}.")
    if "native" in refusal:
        native = refusal["native"]
        if isinstance(native, Mapping):
            words.append(f"Native code {native.get('code')}; its text is data.")
    next_step = special[1] if special else _next_step(refusal, serve_act)
    words.append(f"Next: {next_step}.")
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
    scopes = structured.get("scopes")
    authority = ""
    if isinstance(scopes, list | tuple) and "act" not in scopes:
        # An older gateway may show a configured budget even after act was removed.
        left = None
        authority = (
            "Only action stop is allowed on nm_request. "
            if "stop" in scopes
            else "This grant does not allow nm_request. "
        )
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
    return "Limits from the installed description. " + authority + " ".join(lines)


def _blocks(structured: JsonObject) -> list[types.ContentBlock]:
    return [types.TextContent(type="text", text=json.dumps(structured, ensure_ascii=False))]


def _unknown(structured: JsonObject, action: str) -> str:
    cmd, receipt = structured.get("cmd"), structured.get("receipt")
    stop = action == "stop"
    local = " Use the local stop immediately." if stop else ""
    advice = f"Outcome unknown.{local} Do not send cmd {cmd} again. "
    if stop and receipt in (None, "rcpt:none"):
        return advice + "There is no receipt for this stop. Ask the owner to verify it locally."
    advice += (
        f"With observe permission, read nm_observe mode=command with cmd {cmd}. "
        "Otherwise ask the owner to check that command."
    )
    if stop:
        # Stops always pass, even if the same cmd already names a different action.
        advice += f" Only a matching receipt {receipt} refers to this stop."
    elif action == "renew":
        advice += " A running hold alone does not confirm that its deadline was extended."
    return advice


def _command_hint(structured: JsonObject) -> str | None:
    """A successful lookup can still leave the original action unresolved."""
    command = structured.get("command")
    if structured.get("mode") != "command" or not isinstance(command, Mapping):
        return None
    if command.get("state") in ("not_reached", "stopping"):
        return _STOP_UNCONFIRMED
    if command.get("state") == "unknown":
        why = (
            "The retained history has a gap. Ask the owner to check the equipment."
            if structured.get("gap")
            else "Check the original receipt and read the command again later."
        )
        return (
            "Outcome still unknown. If this was a stop, use the local stop immediately. "
            f"Do not send cmd {command['cmd']} again. {why}"
        )
    refused = command.get("refused")
    if (
        command.get("receipt") == "rcpt:none"
        and isinstance(refused, Mapping)
        and refused.get("reason") == "unsupported"
        and refused.get("field") == "cmd"
    ):
        return (
            "No receipt found. If this was a stop, use the local stop immediately. "
            "Check the original cmd and gateway. "
            "Do not resend an uncertain request just because its record is missing."
        )
    if isinstance(refused, Mapping):
        return (
            "This receipt records a refusal. If this was a stop, use the local stop immediately. "
            "Verify the equipment locally and compare the receipt with the original reply."
        )
    return None


def tool_result(
    structured: JsonObject, serve_act: bool = False, *, action: str = ""
) -> types.CallToolResult:
    """A result: the structured content, the same JSON as text, and a hint for a refusal or an
    unknown outcome. A refusal is a tool execution error, not a protocol error."""
    blocks = _blocks(structured)
    refused = structured.get("refused")
    if isinstance(refused, Mapping):
        hint = explain(refused, serve_act, action=action)
        blocks.append(types.TextContent(type="text", text=hint))
    elif structured.get("state") == "unknown":
        blocks.append(types.TextContent(type="text", text=_unknown(structured, action)))
    elif action == "stop" and structured.get("state") in ("not_reached", "stopping"):
        blocks.append(types.TextContent(type="text", text=_STOP_UNCONFIRMED))
    elif command_hint := _command_hint(structured):
        blocks.append(types.TextContent(type="text", text=command_hint))
    elif (bounds := limits(structured)) is not None:
        blocks.append(types.TextContent(type="text", text=bounds))
    return types.CallToolResult(
        content=blocks, structured_content=dict(structured), is_error=refused is not None
    )


def problem_result(text: str) -> types.CallToolResult:
    """A tool execution error with no valid structured content."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)
