"""A broken gateway gives actionable, non-disclosing answers on both protocol eras."""

import asyncio
from unittest.mock import patch

import pytest
from fake_gateway import LAMP, FakeGateway
from mcp import Client, MCPError
from mcp_types import INTERNAL_ERROR, CallToolResult, TextContent

from neuromast.mcp.seam import GatewayError, JsonObject
from neuromast.mcp.server import build_server
from neuromast.mcp.tools import Tools

pytestmark = pytest.mark.anyio

REQUEST = {
    "action": "request",
    "cmd": "c8",
    "target": LAMP,
    "args": {"for_ms": 400},
    "expect_boot": "b7",
    "expect_rev": 1,
    "expires_ms": 5000,
}
STOP = {"action": "stop", "scope": LAMP, "cmd": "s2"}
PRIVATE = "/owner/private/site.json"


def problem(result: CallToolResult) -> str:
    assert result.is_error and result.structured_content is None
    (block,) = result.content
    assert isinstance(block, TextContent)
    assert PRIVATE not in block.text
    return block.text


@pytest.mark.parametrize("cause", [RuntimeError, ConnectionError])
async def test_a_lost_lookup_prioritizes_a_possible_stop_and_retries_only_the_read(
    cause: type[Exception],
) -> None:
    gateway = FakeGateway()
    error = GatewayError("unavailable")
    error.__cause__ = cause(PRIVATE)
    with (
        patch.object(gateway, "observe", side_effect=error),
        patch.object(gateway, "request", side_effect=RuntimeError(PRIVATE)),
    ):
        tools = Tools(gateway, "agent:act")
        result = await tools.call("nm_observe", {"mode": "command", "cmd": "s2"})
        text = problem(result)
        assert text.index("local stop immediately") < text.index("Retry only the lookup")
        renewal = problem(await tools.call("nm_request", {"action": "renew", "cmd": "hold"}))
        assert "deadline was extended" in renewal and "do not send the request again" in renewal
        assert not gateway.effects


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_failed_grant_lookup_refuses_reads_and_actions_but_stop_still_works(
    mode: str,
) -> None:
    gateway = FakeGateway()
    async with Client(build_server(gateway, "agent:act"), mode=mode) as client:
        await client.list_tools()  # The SDK needs its schema cache when validating the stop.
        with patch.object(gateway, "scopes", side_effect=OSError(PRIVATE)):
            for listing in (client.list_tools, client.list_prompts, client.list_resources):
                with pytest.raises(MCPError) as failed:
                    await listing()
                assert failed.value.code == INTERNAL_ERROR
                assert PRIVATE not in str(failed.value)
                assert "grant" in str(failed.value)
            for tool, args in (("nm_describe", {}), ("nm_request", REQUEST)):
                text = problem(await client.call_tool(tool, args))
                assert "grant" in text and "Nothing was sent" in text
            assert not gateway.calls and not gateway.effects
            stopped = await client.call_tool("nm_request", STOP)
            assert not stopped.is_error and gateway.latched == {LAMP}
        assert (await client.list_tools()).tools


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_unexpected_error_after_dispatch_never_recommends_repeating_the_action(
    mode: str,
) -> None:
    class LostReply(FakeGateway):
        async def request(
            self, principal: str, args: JsonObject, deadline_ms: int | None = None
        ) -> JsonObject:
            await super().request(principal, args, deadline_ms)
            raise RuntimeError(PRIVATE)

    gateway = LostReply()
    async with Client(build_server(gateway, "agent:act"), mode=mode) as client:
        for request in (REQUEST, STOP):
            text = problem(await client.call_tool("nm_request", request))
            assert "do not send the request again" in text
            assert "Nothing was sent" not in text
            assert f"nm_observe mode=command with cmd {request['cmd']}" in text
            if request is STOP:
                assert "local stop" in text
            recovered = await client.call_tool(
                "nm_observe", {"mode": "command", "cmd": request["cmd"]}
            )
            assert recovered.structured_content is not None
            assert (
                recovered.structured_content["command"]["receipt"]
                == gateway.outcomes[str(request["cmd"])]["receipt"]
            )
    assert gateway.effects == [(LAMP, 400)] and gateway.latched == {LAMP}


@pytest.mark.parametrize("cause", [OSError, ValueError])
async def test_no_dispatch_without_deadline_and_no_error_payload_or_wrapped_paths(
    cause: type[Exception],
) -> None:
    class Unavailable(FakeGateway):
        async def describe(self, principal: str, args: JsonObject) -> JsonObject:
            try:
                raise cause(PRIVATE)
            except Exception as exc:
                raise GatewayError(str(exc)) from None

    gateway = Unavailable()
    async with Client(build_server(gateway, "agent:act")) as client:
        with patch.object(gateway, "deadline", side_effect=RuntimeError(PRIVATE)):
            text = problem(await client.call_tool("nm_request", REQUEST))
            assert "Nothing was sent" in text and "clock" in text
            stop = problem(await client.call_tool("nm_request", STOP))
            assert "local stop immediately" in stop and "Nothing was sent" in stop
            assert not gateway.calls
        assert "grant" in problem(await client.call_tool("nm_describe", {}))
        gateway.answer = {"private": PRIVATE}
        text = problem(await client.call_tool("nm_request", REQUEST))
        assert "does not match" in text and "do not send the request again" in text


async def test_client_cancellation_does_not_become_an_error_reply() -> None:
    gateway = FakeGateway()
    with (
        patch.object(gateway, "scopes", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        await Tools(gateway, "agent:act").call("nm_describe", {})


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_disconnected_read_can_resume_without_leaking_transport_or_retrying_a_write(
    mode: str,
) -> None:
    def disconnected(*args: object) -> None:
        try:
            raise ConnectionError(PRIVATE)
        except ConnectionError as exc:
            raise GatewayError(str(exc)) from None

    gateway = FakeGateway()
    with (
        patch.object(gateway, "observe", side_effect=disconnected),
        patch.object(gateway, "request", side_effect=disconnected),
    ):
        async with Client(build_server(gateway, "agent:act"), mode=mode) as client:
            for arguments in ({"mode": "changes", "cursor": "j260"}, {"mode": "snapshot"}):
                message = problem(await client.call_tool("nm_observe", arguments))
                assert "reply was lost" in message and "nm_describe" in message
                assert ("last confirmed cursor" in message) == (arguments["mode"] == "changes")
            for request in (REQUEST, STOP):
                text = problem(await client.call_tool("nm_request", request))
                assert "Repeat" not in text and "do not send the request again" in text
                assert f"nm_observe mode=command with cmd {request['cmd']}" in text
