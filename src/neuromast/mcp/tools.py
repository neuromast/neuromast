"""Tool calls for one principal: list, validate, gate by scope, ask the gateway, check."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import mcp_types as types
from mcp import MCPError
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS
from pydantic import ValidationError

from neuromast.contract.canonical import Json

from .catalogue import BY_NAME, TOOLS, ToolSpec
from .results import problem_result, tool_result
from .seam import Gateway, GatewayError, JsonObject, Scope
from .validate import first_problem

Handler = Callable[[str, JsonObject], Awaitable[JsonObject]]

_CHECK_GRANT = "The gateway could not verify permissions. Check the connection and current grant."
_LOST_LOOKUP = (
    "If this was a stop, use the local stop immediately. "
    "Check the original command ID and gateway. Retry only the lookup."
)


async def safe_gateway_errors(
    ctx: ServerRequestContext[Any, Any], call_next: CallNext
) -> HandlerResult:
    """Keep unexpected resource, prompt and event failures off the legacy error wire."""
    try:
        return await call_next(ctx)
    except (MCPError, ValidationError):
        raise  # The SDK already maps these to protocol errors.
    except Exception:
        raise MCPError(
            INTERNAL_ERROR,
            "The gateway could not answer. Check the site connection and current grant.",
        ) from None


def needed_scopes(spec: ToolSpec, args: JsonObject) -> frozenset[Scope]:
    """Scopes that allow this call: `stop` alone allows only nm_request's stop action (SP-7)."""
    if spec.name == "nm_request" and args.get("action") != "stop":
        return frozenset({"act"})
    return spec.scopes


def _unconfirmed(name: str, args: JsonObject, why: str) -> str:
    text = f"The gateway gave no valid answer: {why}."
    if name == "nm_request" and "cmd" in args:
        cmd = args["cmd"]
        if args.get("action") == "stop":
            text += " Use the local stop immediately and verify the equipment locally."
        elif args.get("action") == "renew":
            text += " Do not assume the original hold deadline was extended."
        text += (
            f" The outcome is not confirmed. With observe permission, read nm_observe "
            f"mode=command with cmd {cmd}. Otherwise ask the owner to check that command. "
            "In either case, do not send the request again."
        )
    elif name == "nm_observe" and args.get("mode") == "command":
        text += " " + _LOST_LOOKUP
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
        try:
            scopes = await self.gateway.scopes(self.principal)
        except Exception:
            raise MCPError(INTERNAL_ERROR, _CHECK_GRANT) from None
        stop_only = "stop" in scopes and "act" not in scopes
        return [
            spec.listing(stop_only and spec.name == "nm_request")
            for spec in TOOLS
            if spec.scopes & scopes
        ]

    async def call(self, name: str, args: JsonObject) -> types.CallToolResult:
        """Run one call; every refusal and problem comes back as a tool execution error."""
        # Take one deadline at ingress so validation, scope lookup and queueing all count.
        try:
            deadline = self.gateway.deadline(args) if name == "nm_request" else None
        except Exception:
            if args.get("action") == "stop":
                return problem_result(
                    "Use the local stop immediately. Nothing was sent. "
                    "The gateway could not establish a deadline. Ask the owner to check the clock."
                )
            return problem_result(
                "Could not establish the request deadline. Nothing was sent. "
                "Check the gateway clock. Use the local stop if needed."
            )
        spec = BY_NAME.get(name)
        if spec is None:
            raise MCPError(INVALID_PARAMS, f"Unknown tool {name}; tools/list names your tools.")
        problem = first_problem(spec.inputs, args)
        if problem is not None:
            if name == "nm_request" and args.get("action") == "stop":
                return problem_result(
                    f"Invalid stop arguments at {problem}. Nothing was sent. "
                    "Use the local stop immediately. Check the named argument."
                )
            return problem_result(
                f"Invalid arguments for {name} at {problem}. Nothing was sent; "
                "fix the arguments and call again."
            )
        # A stop never waits in the gateway's queue for this early scope check: the gateway
        # checks the stop against the grant itself, ahead of all other work (DC-8, SP-14).
        if name != "nm_request" or args.get("action") != "stop":
            try:
                scopes = await self.gateway.scopes(self.principal)
            except Exception:
                return problem_result(_CHECK_GRANT + " Nothing was sent.")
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
            problem = first_problem(spec.outputs, structured)
            if problem is not None:
                # A schema diagnostic can contain the entire rejected gateway payload.
                why = f"its result does not match {name}.result.json"
                return problem_result(_unconfirmed(name, args, why))
            return self._result(structured, action=str(args.get("action", "")))
        except GatewayError as error:
            # The gateway seam has public messages, but wrapped failures can name a file.
            cause = error.__cause__ or error.__context__
            if name == "nm_observe" and isinstance(cause, ConnectionError):
                # A disconnected read says nothing about the state of the device.
                # Only a read can be repeated. Never copy transport text to the client.
                if args.get("mode") == "command":
                    return problem_result("The command lookup lost its connection. " + _LOST_LOOKUP)
                retry = (
                    "Repeat the read using your last confirmed cursor."
                    if args.get("mode") == "changes"
                    else "Repeat this read when the connection is available."
                )
                return problem_result(
                    "The observation reply was lost or never arrived. "
                    "Check the route and grant with nm_describe. " + retry
                )
            why = "the gateway is unavailable" if cause is not None else str(error)
        except Exception:
            # Dispatch may have completed before the exception. Never advise a blind retry.
            why = "the gateway could not confirm the operation"
        return problem_result(_unconfirmed(name, args, why))

    def _result(self, structured: JsonObject, *, action: str = "") -> types.CallToolResult:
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
        return tool_result(structured, serve_act=serve_act, action=action)
