"""Optional fleet tools on one owner's explicitly selected stdio connection."""

import asyncio
import concurrent.futures
import threading
from dataclasses import dataclass

import mcp_types as types

from neuromast.fleet.server import INSTRUCTIONS, PREFIX, Surface, problem

from .seam import Gateway, GatewayError


@dataclass(frozen=True)
class Attachment:
    surface: Surface
    simulated: bool = False

    @property
    def instructions(self) -> str:
        scope = (
            "Fleet uses a separate temporary sensor simulation."
            if self.simulated
            else "Fleet operates on a separately approved local inventory."
        )
        return f"{scope} Only nm_request can request physical effects. {INSTRUCTIONS}"

    def handles(self, name: str) -> bool:
        return name.startswith(PREFIX)

    async def _view(self, gateway: Gateway, principal: str) -> Surface | None:
        # Never let a previous tools/list answer confer access after the grant changes.
        scopes = await gateway.scopes(principal)
        if "observe" not in scopes:
            return None
        if self.simulated or "build" in scopes:
            return self.surface
        return Surface(self.surface.home, "read")

    async def listed(self, gateway: Gateway, principal: str) -> list[types.Tool]:
        try:
            view = await self._view(gateway, principal)
        except GatewayError:
            return []
        return view.listed() if view else []

    async def invoke(
        self, gateway: Gateway, principal: str, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        try:
            view = await self._view(gateway, principal)
        except GatewayError:
            return problem("grant_unknown", "Grant check unavailable.", "read_gateway_status")
        if not view:
            return problem("grant_expired", "Observe permission required.", "check_grant")
        action = params.name.removeprefix(PREFIX)
        if not view.allowed(action):
            return problem("access_denied", "Unknown or disabled fleet tool.", "list_tools")
        loop = asyncio.get_running_loop()
        closed = threading.Event()

        def available() -> bool:
            """Recheck the owner grant between calls, including slow model preparation."""
            if closed.is_set() or loop.is_closed():
                return False
            future = asyncio.run_coroutine_threadsafe(self._view(gateway, principal), loop)
            try:
                active = future.result(timeout=3.0)
            except (GatewayError, TimeoutError, concurrent.futures.CancelledError):
                future.cancel()
                return False
            return not closed.is_set() and active is not None and active.allowed(action)

        try:
            result = await asyncio.to_thread(
                view.call, params.name, params.arguments or {}, available=available
            )
            # The result may carry sensor data. Listing it was a different decision.
            try:
                final = await self._view(gateway, principal)
            except GatewayError:
                final = None
            if final is None or not final.allowed(action):
                return problem(
                    "grant_changed",
                    "Access changed during the call. Check the outcome before any further change.",
                    "check_grant_then_read_status",
                )
            return result
        finally:
            closed.set()
