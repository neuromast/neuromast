"""`neuromast serve --http`: the MCP server over Streamable HTTP on a loopback address.

One gateway, one or more principals: the owner names the tokens to serve, and every request
carries one of them as a bearer token. Each principal has its own MCP server and its own
sessions, so one client's grant, sessions and disconnects never touch another's; the gateway
names the caller in every receipt and journal entry. Signed webhooks deliver `nm.note` to
routes the owner registered. OAuth is not built, so the server refuses any address that is
not loopback.
"""

import hmac
import ipaddress
import socket
import sys
from collections.abc import AsyncGenerator, Callable, Generator, Mapping, Sequence
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    contextmanager,
)

import anyio
import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from .seam import Gateway
from .serve import wall_clock
from .server import build_server
from .webhook import Clock, Webhooks, https_post

PATH = "/mcp"


class _LoopbackServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, announce: Callable[[], None]) -> None:
        super().__init__(config)
        self.announce = announce

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await super().startup(sockets)
        except SystemExit as error:
            # Uvicorn exits its CLI on lifespan failure. An embedded caller owns its process.
            raise OSError("Streamable HTTP application failed to start") from error

    async def main_loop(self) -> None:
        # Uvicorn enters the loop only after the ASGI lifespan has started and the
        # listening socket has been attached to the event loop.
        try:
            self.announce()
            await super().main_loop()
        except BaseException:
            # Uvicorn normally shuts down after the loop returns. A cancelled host
            # or a failed readiness callback takes the exceptional path instead.
            with anyio.move_on_after(6, shield=True):
                await self.shutdown()
            raise


class _ManagedServer(_LoopbackServer):
    @contextmanager
    def capture_signals(self) -> Generator[None]:
        # When the caller supplies a stop event, it manages shutdown and the trace footer.
        yield


def loopback(host: str) -> bool:
    """Whether `host` names only this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def loopback_address(text: str) -> tuple[str, int]:
    """Parse a loopback listener address from a command line."""
    host, sep, port = text.rpartition(":")
    if not sep or not host or not port.isascii() or not port.isdigit() or int(port) > 65535:
        raise ValueError("--http takes HOST:PORT, such as 127.0.0.1:8765")
    if not loopback(host):
        raise ValueError("serve HTTP on a loopback address; OAuth for remote clients is not built")
    return host, int(port)


class Bearer:
    """Route each HTTP request to the MCP server of the principal its bearer token names.

    `tokens` maps each token the owner chose to serve to its principal; any other token, even
    one the gateway knows, gets 401 and a challenge. The gateway still authenticates every
    request. Each principal's server keeps its own sessions, so a session id is only found
    under that principal's token. `lifespans` start and stop every session manager together.
    """

    def __init__(
        self,
        apps: Mapping[str, ASGIApp],
        gateway: Gateway,
        tokens: Mapping[str, str],
        lifespans: Sequence[Callable[[], AbstractAsyncContextManager[None]]] = (),
    ) -> None:
        self.apps = dict(apps)
        self.gateway = gateway
        self.tokens = dict(tokens)
        self.lifespans = tuple(lifespans)

    def _served(self, presented: str) -> str | None:
        """The principal a served token names, compared in constant time; None otherwise."""
        given = presented.encode()
        found = [p for t, p in self.tokens.items() if hmac.compare_digest(t.encode(), given)]
        return found[0] if found else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on only with a served principal's `Authorization: Bearer` header."""
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope["type"] != "http":  # the listener serves no WebSockets
            return
        headers = dict(scope["headers"])
        value = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, presented = value.partition(" ")
        presented = presented.strip()
        served = self._served(presented) if scheme.lower() == "bearer" and presented else None
        named = await self.gateway.authenticate(presented) if served else None
        app = self.apps.get(served) if served and named == served else None
        if app is None:
            challenge = [(b"www-authenticate", b'Bearer realm="neuromast"')]
            await send({"type": "http.response.start", "status": 401, "headers": challenge})
            await send(
                {
                    "type": "http.response.body",
                    "body": b"Bearer token required. Retry with the owner-issued token.\n",
                }
            )
            return
        await app(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        """Start every principal's session manager, and stop them all at shutdown."""
        await receive()  # lifespan.startup
        async with AsyncExitStack() as running:
            for lifespan in self.lifespans:
                await running.enter_async_context(lifespan())
            await send({"type": "lifespan.startup.complete"})
            await receive()  # lifespan.shutdown
        await send({"type": "lifespan.shutdown.complete"})


async def serve_http(
    gateway: Gateway,
    tokens: str | Sequence[str],
    host: str,
    port: int,
    *,
    clock: Clock = wall_clock,
) -> None:
    """Serve each principal the owner's `tokens` name on `http://host:port/mcp` until
    interrupted, each under its own grant; two tokens for one principal share its server."""
    if not loopback(host):
        raise ValueError("serve HTTP on a loopback address; OAuth for remote clients is not built")
    listed = [tokens] if isinstance(tokens, str) else list(tokens)
    if not listed:
        raise ValueError("name at least one token to serve")
    served: dict[str, str] = {}
    for index, token in enumerate(listed, 1):
        principal = await gateway.authenticate(token)
        if principal is None:
            which = f"token {index} of {len(listed)}" if len(listed) > 1 else "the token"
            raise PermissionError(f"{which} names no principal; the owner issues one")
        served[token] = principal
    principals = list(dict.fromkeys(served.values()))
    webhooks = Webhooks(gateway, https_post, clock)
    # The SDK only enables these checks automatically for its default host spellings.
    hosts = {"localhost", "127.0.0.1", "[::1]"}
    if host != "localhost":
        ip = ipaddress.ip_address(host.strip("[]"))
        hosts.add(f"[{ip}]" if ip.version == 6 else str(ip))
        if ip.version == 6:
            hosts.add(f"[{host.strip('[]')}]")
    allowed = [value for name in sorted(hosts) for value in (name, f"{name}:*")]
    security = TransportSecuritySettings(
        allowed_hosts=allowed, allowed_origins=[f"http://{value}" for value in allowed]
    )
    apps: dict[str, ASGIApp] = {}
    lifespans: list[Callable[[], AbstractAsyncContextManager[None]]] = []
    for principal in principals:
        server = build_server(gateway, principal, webhooks=webhooks)
        apps[principal] = server.streamable_http_app(
            streamable_http_path=PATH, transport_security=security
        )
        lifespans.append(server.session_manager.run)
    print(f"neuromast serve: principals {', '.join(principals)}", file=sys.stderr)
    app = Bearer(apps, gateway, served, lifespans)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(webhooks.run)
        await listen(app, host, port)
        tasks.cancel_scope.cancel()


@asynccontextmanager
async def _owned_lifespan(app: ASGIApp) -> AsyncGenerator[ASGIApp]:
    """Uvicorn starts the ASGI lifespan in a separate task outside our cancel scope."""
    lifetime = anyio.CancelScope()
    closed = anyio.Event()

    async def tracked(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            await app(scope, receive, send)
            return
        try:
            with lifetime:
                await app(scope, receive, send)
        finally:
            closed.set()

    try:
        yield tracked
    finally:
        # Normal shutdown sends lifespan.shutdown first. An interrupted startup
        # never reaches that path, so release its pending context managers here.
        if not closed.is_set():
            lifetime.cancel()
            with anyio.move_on_after(1, shield=True):
                await closed.wait()


async def listen(
    app: ASGIApp,
    host: str,
    port: int,
    *,
    ready: Callable[[int], None] | None = None,
    stop: anyio.Event | None = None,
) -> None:
    """Announce a loopback listener after ASGI startup. A stop event owns shutdown."""
    if not loopback(host):
        raise ValueError("serve HTTP on a loopback address")
    family = socket.AF_INET6 if ":" in host.strip("[]") else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host.strip("[]"), port))
        bound: int = listener.getsockname()[1]

        def announce() -> None:
            address = f"[{host.strip('[]')}]" if family == socket.AF_INET6 else host
            url = f"http://{address}:{bound}{PATH}"
            print(f"neuromast serve: Streamable HTTP on {url}", file=sys.stderr)
            if ready is not None:
                ready(bound)

        async with _owned_lifespan(app) as tracked:
            config = uvicorn.Config(
                tracked, log_level="warning", lifespan="on", ws="none", timeout_graceful_shutdown=5
            )
            if stop is None:
                await _LoopbackServer(config, announce).serve(sockets=[listener])
                return
            server = _ManagedServer(config, announce)
            serving = anyio.CancelScope()

            async def stop_when_set(event: anyio.Event) -> None:
                await event.wait()
                server.should_exit = True
                if not server.started:
                    serving.cancel()

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(stop_when_set, stop)
                with serving:
                    await server.serve(sockets=[listener])
                tasks.cancel_scope.cancel()
