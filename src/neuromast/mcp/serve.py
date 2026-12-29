"""`neuromast serve`: the MCP server over stdio for Claude Code, with the channel shim."""

import sys
import time
from typing import TYPE_CHECKING, Any

import anyio
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

from neuromast.mcp.stdio import stdio_server

from . import channel
from .seam import Gateway, GatewayError
from .server import build_server
from .webhook import Clock, Webhooks, https_post

if TYPE_CHECKING:
    from .attached import Attachment

CHANNEL_DRAIN_S = 1.0


def _report_incomplete_channel() -> None:
    print(
        "neuromast serve: channel delivery interrupted. "
        "Recover pending notes with nm_observe mode=changes from the last saved cursor.",
        file=sys.stderr,
    )


def wall_clock() -> int:
    """Milliseconds since the Unix epoch."""
    return time.time_ns() // 1_000_000


async def serve_stdio(
    gateway: Gateway,
    token: str,
    *,
    push_notes: bool = True,
    push_every_s: float = 5.0,
    clock: Clock = wall_clock,
    fleet: "Attachment | None" = None,
) -> None:
    """Serve one principal, named by its stdio token, until the client closes stdin.

    With `push_notes`, new notes also reach the session as Claude Code channel events.
    """
    principal = await gateway.authenticate(token)
    if principal is None:
        raise PermissionError("the stdio token names no principal; the owner issues one")
    webhooks = Webhooks(gateway, https_post, clock)
    experimental = channel.CAPABILITY if push_notes else None
    server = build_server(
        gateway,
        principal,
        webhooks=webhooks,
        fleet=fleet,
        extra=channel.INSTRUCTIONS if push_notes else "",
        experimental=experimental,
    )
    ready = anyio.Event()
    closing = anyio.Event()
    drained = anyio.Event()

    async def mark_ready(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        result = await call_next(ctx)
        if ctx.method != "initialize":
            ready.set()  # the client has finished its handshake, or speaks the modern protocol
        return result

    server.middleware.append(mark_ready)

    paused = False

    async def push_once(shim: channel.ChannelShim) -> int:
        # A grant revoked or expired, or without observe, leaves nothing to push for now.
        nonlocal paused
        try:
            pushed = await shim.push_once()
        except GatewayError:
            if not paused:
                print(
                    "neuromast serve: channel paused: the gateway gave no notes; "
                    "retrying each period.",
                    file=sys.stderr,
                )
            paused = True
            return 0
        paused = False
        return pushed

    async def push(shim: channel.ChannelShim) -> None:
        try:
            await ready.wait()
            while not closing.is_set():
                await push_once(shim)
                with anyio.move_on_after(push_every_s):
                    await closing.wait()
            # Finish publishing from the same cursor after the request loop closes.
            while await push_once(shim):
                pass
        except (anyio.ClosedResourceError, anyio.BrokenResourceError):
            _report_incomplete_channel()
        finally:
            drained.set()

    options = server.create_initialization_options(experimental_capabilities=experimental)
    async with (
        stdio_server() as (read, write),
        write.clone() as channel_write,  # The SDK closes its own handle when it sees EOF.
        anyio.create_task_group() as tasks,
    ):
        tasks.start_soon(webhooks.run)
        if push_notes:
            shim = channel.ChannelShim(gateway, principal, channel.stdio_notify(channel_write))
            tasks.start_soon(push, shim)
        await server.run(read, write, options)
        if push_notes and ready.is_set():
            closing.set()
            with anyio.move_on_after(CHANNEL_DRAIN_S) as drain:
                await drained.wait()
            if drain.cancelled_caught:
                _report_incomplete_channel()
        tasks.cancel_scope.cancel()
