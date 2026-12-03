"""The Python API: `observe()` for one read, `Client` for a session, `Options` for both.

The default reads the simulator and cannot act. The client talks MCP to `neuromast serve`
in a child process or to a running server on loopback HTTP.
"""

import sys
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Literal, Self, cast
from urllib.parse import urlsplit

import anyio
import httpx2
import mcp
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import StreamableHTTPError, streamable_http_client

from .contract.canonical import Json
from .errors import ServerError, ToolError, UnconfirmedError
from .mcp.results import explain
from .mcp.streamable import PATH, loopback

Record = dict[str, Json]
"""One tool result's structured content, such as a fact, a card or a receipt."""


@dataclass(frozen=True)
class Options:
    """Which server to start and as whom; the default reads the simulator and cannot act."""

    home: Path | None = None
    """The simulator's records: `~/.neuromast/sim` unless set; paired on first use."""
    act: bool = False
    """Use the act grant the owner issued; the device still enforces every limit."""
    server: Sequence[str] = ()
    """Another server command to run over stdio, instead of the simulator."""
    timeout_s: float = 30.0
    """How long to wait for one answer."""
    soil: int | Literal["open"] | None = None
    """The simulated soil probe's raw count, or `"open"` for an unplugged probe."""
    lose_reply: int = 0
    """How many of the simulator's replies to drop, starting with the reply to the next write."""
    tick_ms: int = 0
    """The simulated node's clock at start; 60000 or more starts it past the boot inhibit."""
    url: str | None = None
    """Loopback HTTP endpoint. A bare origin uses the server's /mcp path."""
    token: str | None = field(default=None, repr=False)
    """The owner-issued bearer token for an authenticated HTTP server."""

    def endpoint(self) -> str:
        if self.url is None:
            raise ValueError("set Options(url=...) for Streamable HTTP")
        address = urlsplit(self.url)
        if (
            address.scheme != "http"
            or not loopback(address.hostname or "")
            or address.username is not None
            or address.query
            or address.fragment
        ):
            raise ValueError("use an HTTP loopback URL and pass any bearer token separately")
        return address._replace(path=PATH if address.path in ("", "/") else address.path).geturl()

    def command(self) -> list[str]:
        """The server command line."""
        if self.server:
            return list(self.server)
        serve = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--no-channel"]
        serve += ["--home", str(self.home)] if self.home else []
        serve += ["--soil", str(self.soil)] if self.soil is not None else []
        serve += ["--lose-reply", str(self.lose_reply)] if self.lose_reply else []
        serve += ["--tick", str(self.tick_ms)] if self.tick_ms else []
        return serve + (["--act"] if self.act else [])


@dataclass(frozen=True)
class Refusal:
    """A refused call: who refused, why, the limit, the value sent and the next valid step."""

    reason: str
    enforcer: str
    retry: str
    field: str | None
    value: Json
    bound: Json
    unit: str | None
    explanation: str
    """One plain sentence that ends with the next step."""
    retry_after_ms: int | None = None
    """How long to wait when `retry` is `later`."""

    @classmethod
    def of(cls, refused: Mapping[str, Json], explanation: str | None = None) -> Self:
        """The value for a result's `refused` member, with the server's own sentence if given."""
        field, unit = refused.get("field"), refused.get("unit")
        wait = refused.get("retry_after_ms")
        return cls(
            reason=str(refused["reason"]),
            enforcer=str(refused["enforcer"]),
            retry=str(refused["retry"]),
            field=field if isinstance(field, str) else None,
            value=refused.get("value"),
            bound=refused.get("bound"),
            unit=unit if isinstance(unit, str) else None,
            explanation=explanation or explain(refused),
            retry_after_ms=wait if isinstance(wait, int) else None,
        )


class Client:
    """A session with one Neuromast server, used as `async with Client() as client`."""

    def __init__(self, options: Options | None = None) -> None:
        self.options = options or Options()
        self._stack = AsyncExitStack()
        self._session: mcp.Client | None = None

    async def __aenter__(self) -> Self:
        try:
            if self.options.url is None:
                command = self.options.command()
                params = StdioServerParameters(command=command[0], args=command[1:])
                session = mcp.Client(params, read_timeout_seconds=self.options.timeout_s)
            else:
                url = self.options.endpoint()
                headers = (
                    {"Authorization": f"Bearer {self.options.token}"} if self.options.token else {}
                )
                http = await self._stack.enter_async_context(
                    httpx2.AsyncClient(
                        headers=headers, trust_env=False, timeout=self.options.timeout_s
                    )
                )
                transport = streamable_http_client(url, http_client=http)
                session = mcp.Client(transport, read_timeout_seconds=self.options.timeout_s)
            self._session = await self._stack.enter_async_context(session)
        except* (OSError, mcp.MCPError, httpx2.HTTPError, StreamableHTTPError) as group:
            await self._stack.aclose()
            first = group.exceptions[0]
            problem = (
                "could not connect to the Neuromast server"
                if self.options.url is not None
                else "the Neuromast server did not start"
            )
            raise ServerError(f"{problem}: {first}") from group
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._session = None
        await self._stack.aclose()

    async def call(self, tool: str, arguments: Mapping[str, Json]) -> Record | Refusal:
        """Call one tool; a refusal comes back as a `Refusal`, never as an exception."""
        if self._session is None:
            raise ServerError("use the client inside `async with`")
        try:
            result = await self._session.call_tool(tool, dict(arguments))
        except mcp.MCPError as error:
            raise ServerError(f"{tool} failed: {error}") from error
        structured = cast(Record, result.structured_content or {})
        refused = structured.get("refused")
        if isinstance(refused, Mapping):
            # The server's sentence after the JSON knows what the server runs, such as --sim.
            texts = [getattr(block, "text", "") for block in result.content]
            said = texts[1] if len(texts) == 2 and texts[1].startswith("Refused by ") else None
            return Refusal.of(cast(Mapping[str, Json], refused), said)
        if result.is_error:
            text = " ".join(getattr(block, "text", "") for block in result.content)
            raise ToolError(text or f"{tool} gave no valid answer")
        return structured

    async def describe(self, what: str | None = None, ident: str | None = None) -> Record:
        """The site card, or one record (`what` of thing, objective, grant or approvals)."""
        arguments: dict[str, Json] = {"what": what} if what else {}
        arguments |= {"id": ident} if ident else {}
        return _record(await self.call("nm_describe", arguments))

    async def observe(self, subject: str | None = None) -> list[Record]:
        """Every fact the grant can see, from one journal revision, each with unit and age."""
        arguments: dict[str, Json] = {"mode": "snapshot"}
        arguments |= {"subject": subject} if subject else {}
        facts = _record(await self.call("nm_observe", arguments)).get("facts")
        return [cast(Record, fact) for fact in cast(list[Json], facts or [])]

    async def request(
        self,
        target: str,
        args: Mapping[str, Json],
        *,
        dry_run: bool = False,
        cmd: str | None = None,
        expires_ms: int = 5000,
    ) -> Record | Refusal:
        """Ask for one effect on `target` (a thing id and output ref), or check it with `dry_run`.

        The thing's boot and revision are read first; a new `cmd` is made unless one is given.
        If the reply is lost, `UnconfirmedError` carries the `cmd`: read the outcome with
        `command(cmd)` and never send the request again.
        """
        arguments: dict[str, Json] = {"target": target, "args": dict(args)}
        arguments["cmd"] = cmd or f"py-{uuid.uuid4().hex[:16]}"
        if dry_run:
            return await self.call("nm_request", arguments | {"action": "dry_run"})
        thing = (await self.describe("thing", target.rpartition("/")[0])).get("thing_state")
        state = cast(Mapping[str, Json], thing or {})
        arguments |= {"expect_boot": state.get("boot"), "expect_rev": state.get("rev")}
        arguments |= {"action": "request", "expires_ms": expires_ms}
        return await self._effect(arguments)

    async def command(self, cmd: str) -> Record | Refusal:
        """The recorded outcome of one `cmd`, read without sending anything again.

        The record holds `state` (and `basis` once known), or the command's own `refused`, with
        its `receipt`. `unknown` means the reply was lost: read again later, never resend. A
        `Refusal` means the lookup was refused, such as for a `cmd` no request was recorded with.
        """
        answer = await self.call("nm_observe", {"mode": "command", "cmd": cmd})
        if isinstance(answer, Refusal):
            return answer
        view = cast(Record, answer.get("command") or {})
        refused = view.get("refused")
        if view.get("receipt") == "rcpt:none" and isinstance(refused, Mapping):
            return Refusal.of(cast(Mapping[str, Json], refused))
        return view

    async def stop(self, scope: str, cmd: str | None = None) -> Record | Refusal:
        """Stop a domain (`<thing id>/<domain>` or `/all`); the device latches it.

        A lost reply raises `UnconfirmedError` with the `cmd`, as for `request`.
        """
        arguments: dict[str, Json] = {"action": "stop", "scope": scope}
        arguments["cmd"] = cmd or f"py-{uuid.uuid4().hex[:16]}"
        return await self._effect(arguments)

    async def _effect(self, arguments: dict[str, Json]) -> Record | Refusal:
        """Send one `nm_request` that may act; a lost reply names its `cmd` to read back."""
        if self._session is None:
            raise ServerError("use the client inside `async with`")
        try:
            return await self.call("nm_request", arguments)
        except ServerError as error:  # the write may have gone out: the outcome is unknown
            raise UnconfirmedError(str(arguments["cmd"]), error) from error


def _record(answer: Record | Refusal) -> Record:
    if isinstance(answer, Refusal):  # a read is refused only when the grant changed meanwhile
        raise ToolError(answer.explanation)
    return answer


def observe(options: Options | None = None) -> list[Record]:
    """Read every fact once, from the simulator unless `options` say otherwise."""

    async def read() -> list[Record]:
        async with Client(options) as client:
            return await client.observe()

    return anyio.run(read)
