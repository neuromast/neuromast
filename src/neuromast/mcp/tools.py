"""Tool calls for one principal: list, validate, gate by scope, ask the gateway, check."""

from collections.abc import Awaitable, Callable, Mapping

import mcp_types as types
from mcp import MCPError
from mcp_types import INVALID_PARAMS

from neuromast.contract.canonical import Json

from .catalogue import BY_NAME, TOOLS, ToolSpec
from .results import problem_result, tool_result
from .seam import Gateway, GatewayError, JsonObject, Scope
from .validate import first_problem

Handler = Callable[[str, JsonObject], Awaitable[JsonObject]]


def needed_scopes(spec: ToolSpec, args: JsonObject) -> frozenset[Scope]:
    """Scopes that allow this call: `stop` alone allows only nm_request's stop action (SP-7)."""
    if spec.name == "nm_request" and args.get("action") != "stop":
        return frozenset({"act"})
    return spec.scopes


def _unconfirmed(name: str, args: JsonObject, why: str) -> str:
    text = f"The gateway gave no valid answer: {why}."
    if name == "nm_request" and "cmd" in args:
        cmd = args["cmd"]
        text += (
            f" The outcome is not confirmed. Read nm_observe mode=command with cmd {cmd} "
            "before anything else, and do not send the request again."
        )
    elif name == "nm_observe" and args.get("mode") == "command":
        text += " Check the command ID against the original request and read its outcome again."
    elif name in ("nm_describe", "nm_observe", "nm_evidence"):
        text += " Check nm_describe for the current route and grant before retrying the read."
    else:
        text += " Check the operation's status before repeating any change."
    return text


class Tools:
    """The eight tools as one principal sees them."""

    def __init__(self, gateway: Gateway, principal: str) -> None:
        self.gateway = gateway
        self.principal = principal
        self.handlers: dict[str, Handler] = {
            "nm_describe": gateway.describe,
            "nm_observe": gateway.observe,
            "nm_evidence": gateway.evidence,
            "nm_objective": gateway.objective,
            "nm_request": gateway.request,
            "nm_routine": gateway.routine,
            "nm_setup": gateway.setup,
            "nm_artifact": gateway.artifact,
        }

    async def listed(self) -> list[types.Tool]:
        """The caller's tools only, in the registry's fixed order."""
        scopes = await self.gateway.scopes(self.principal)
        stop_only = "stop" in scopes and "act" not in scopes
        return [
            spec.listing(stop_only and spec.name == "nm_request")
            for spec in TOOLS
            if spec.scopes & scopes
        ]

    async def call(self, name: str, args: JsonObject) -> types.CallToolResult:
        """Run one call; every refusal and problem comes back as a tool execution error."""
        # Take one deadline at ingress so validation, scope lookup and queueing all count.
        deadline = self.gateway.deadline(args) if name == "nm_request" else None
        spec = BY_NAME.get(name)
        if spec is None:
            raise MCPError(INVALID_PARAMS, f"Unknown tool {name}; tools/list names your tools.")
        problem = first_problem(spec.inputs, args)
        if problem is not None:
            return problem_result(
                f"Invalid arguments for {name} at {problem}. Nothing was sent; "
                "fix the arguments and call again."
            )
        # A stop never waits in the gateway's queue for this early scope check: the gateway
        # checks the stop against the grant itself, ahead of all other work (DC-8, SP-14).
        if name != "nm_request" or args.get("action") != "stop":
            scopes = await self.gateway.scopes(self.principal)
            needed = needed_scopes(spec, args)
            if not needed & scopes:
                refusal: dict[str, Json] = {
                    "reason": "denied",
                    "field": "scope",
                    "value": sorted(needed),
                    "bound": sorted(scopes),
                    "enforcer": "gateway",
                    "retry": "after_owner",
                }
                return self._result({"refused": refusal})
        try:
            if name == "nm_request":
                structured = await self.gateway.request(self.principal, args, deadline)
            else:
                structured = await self.handlers[name](self.principal, args)
        except GatewayError as error:
            return problem_result(_unconfirmed(name, args, str(error)))
        problem = first_problem(spec.outputs, structured)
        if problem is not None:
            why = f"its result does not match {name}.result.json at {problem}"
            return problem_result(_unconfirmed(name, args, why))
        return self._result(structured)

    def _result(self, structured: JsonObject) -> types.CallToolResult:
        """Under --sim the server knows its own act grant, so a scope refusal that grant would
        lift says to serve with --act; any other refusal keeps the general words."""
        act: frozenset[str] = getattr(self.gateway, "act_scopes", frozenset())
        refused = structured.get("refused")
        needed = refused.get("value") if isinstance(refused, Mapping) else None
        serve_act = (
            isinstance(refused, Mapping)
            and (refused.get("reason"), refused.get("field")) == ("denied", "scope")
            and isinstance(needed, list)
            and bool(act.intersection(map(str, needed)))
        )
        return tool_result(structured, serve_act=serve_act)
