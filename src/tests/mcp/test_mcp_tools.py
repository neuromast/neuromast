"""The eight tools over an in-process MCP client: listing, results, refusals and annotations."""

import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fake_gateway import LAMP, THING, FakeGateway, record
from mcp import Client, MCPError
from mcp_types import CallToolResult, TextContent

from neuromast.mcp.catalogue import TOOLS
from neuromast.mcp.server import build_server

pytestmark = pytest.mark.anyio

REQUEST = {
    "action": "request",
    "target": LAMP,
    "args": {"for_ms": 400},
    "cmd": "c8",
    "expect_boot": "b7",
    "expect_rev": 1,
    "expires_ms": 5000,
}


@asynccontextmanager
async def connect(
    principal: str, gateway: FakeGateway, mode: str = "auto"
) -> AsyncGenerator[Client]:
    async with Client(build_server(gateway, principal), mode=mode) as client:
        yield client


def texts(result: CallToolResult) -> list[str]:
    return [block.text for block in result.content if isinstance(block, TextContent)]


@pytest.mark.parametrize(
    ("principal", "names"),
    [
        ("agent:reader", ["nm_describe", "nm_observe"]),
        ("agent:stopper", ["nm_request"]),
        (
            "agent:act",
            ["nm_describe", "nm_observe", "nm_objective", "nm_request", "nm_routine", "nm_setup"],
        ),
        ("agent:none", []),
    ],
)
async def test_a_caller_sees_only_its_tools_in_fixed_order(
    principal: str, names: list[str]
) -> None:
    async with connect(principal, FakeGateway()) as client:
        listed = (await client.list_tools()).tools
    assert [tool.name for tool in listed] == names


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_every_tool_has_title_description_both_schemas_and_hints(mode: str) -> None:
    gateway = FakeGateway()
    gateway.widen("agent:act", "evidence", "build")
    async with connect("agent:act", gateway, mode) as client:
        listed = (await client.list_tools()).tools
    assert [tool.name for tool in listed] == [spec.name for spec in TOOLS]
    for tool in listed:
        assert tool.title and tool.description and tool.annotations
        assert tool.input_schema["type"] == "object" and tool.output_schema is not None
        assert tool.annotations.open_world_hint is False
        refs = re.findall(
            r'"\$ref": "([^"]*)"', json.dumps([tool.input_schema, tool.output_schema])
        )
        assert all(ref.startswith("#/$defs/") for ref in refs)


async def test_a_stop_only_caller_is_told_it_may_only_stop() -> None:
    async with connect("agent:stopper", FakeGateway()) as client:
        (tool,) = (await client.list_tools()).tools
    assert tool.description and "only action stop is allowed" in tool.description


async def test_a_result_carries_structured_content_and_the_same_json_as_text() -> None:
    async with connect("agent:reader", FakeGateway()) as client:
        result = await client.call_tool("nm_describe", {})
    assert not result.is_error
    assert result.structured_content is not None
    assert json.loads(texts(result)[0]) == result.structured_content
    assert result.structured_content["scopes"] == ["observe"]


async def test_an_overlong_pulse_is_refused_with_its_limit_value_and_next_step() -> None:
    gateway = FakeGateway()
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool(
            "nm_request", {**REQUEST, "args": {"for_ms": 900}, "cmd": "c9"}
        )
        retry = await client.call_tool(
            "nm_request", {**REQUEST, "args": {"for_ms": 500}, "cmd": "c10"}
        )
    assert result.is_error
    assert result.structured_content is not None
    refused = result.structured_content["refused"]
    assert (refused["field"], refused["value"], refused["bound"]) == ("for_ms", 900, 500)
    explanation = texts(result)[1]
    assert (
        "Refused by device" in explanation and "900 ms" in explanation and "500 ms" in explanation
    )
    assert "Next: never resend this value; send a new cmd within the bound." in explanation
    assert not retry.is_error and gateway.effects == [(LAMP, 500)]


async def test_a_retry_with_the_same_cmd_returns_the_first_outcome_and_acts_once() -> None:
    gateway = FakeGateway()
    async with connect("agent:act", gateway) as client:
        first = await client.call_tool("nm_request", REQUEST)
        again = await client.call_tool("nm_request", REQUEST)
    assert first.structured_content is not None and again.structured_content is not None
    assert again.structured_content["dup"] is True
    assert again.structured_content["receipt"] == first.structured_content["receipt"]
    assert gateway.effects == [(LAMP, 400)]


async def test_a_lost_reply_is_reported_unknown_with_a_do_not_resend_hint() -> None:
    gateway = FakeGateway()
    gateway.lose_reply.add("q1")
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool("nm_request", {**REQUEST, "cmd": "q1"})
        read = await client.call_tool("nm_observe", {"mode": "command", "cmd": "q1"})
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["state"] == "unknown"
    assert "Do not send cmd q1 again" in texts(result)[1]
    assert read.structured_content is not None
    assert read.structured_content["command"]["state"] == "unknown"
    assert gateway.effects == [(LAMP, 400)]


async def test_a_stop_only_caller_may_stop_but_not_act() -> None:
    gateway = FakeGateway()
    stop = {"action": "stop", "scope": LAMP, "cmd": "s1"}
    async with connect("agent:stopper", gateway) as client:
        stopped = await client.call_tool("nm_request", stop)
        acted = await client.call_tool("nm_request", REQUEST)
    assert not stopped.is_error and stopped.structured_content is not None
    assert stopped.structured_content["latched"] is True
    assert acted.is_error and acted.structured_content is not None
    refused = acted.structured_content["refused"]
    assert (refused["reason"], refused["field"], refused["value"]) == ("denied", "scope", ["act"])
    assert "this needs scope act; your grant holds stop" in texts(acted)[1]
    assert gateway.calls == ["request"] and gateway.effects == []


@pytest.mark.parametrize("state", ["stopping", "not_reached"])
async def test_a_remote_latch_alone_does_not_establish_safety(state: str) -> None:
    gateway = FakeGateway()
    gateway.answer = {
        "cmd": "s2",
        "receipt": "rcpt:0002",
        "journal_rev": 2,
        "state": state,
        "basis": "reported",
        "latched": True,
    }
    async with connect("agent:stopper", gateway) as client:
        result = await client.call_tool(
            "nm_request", {"action": "stop", "scope": LAMP, "cmd": "s2"}
        )
    assert not result.is_error and result.structured_content == gateway.answer
    assert "local stop" in texts(result)[1]


async def test_a_malformed_stop_still_points_to_the_local_stop() -> None:
    gateway = FakeGateway()
    async with connect("agent:stopper", gateway) as client:
        result = await client.call_tool("nm_request", {"action": "stop", "scope": LAMP})
    assert result.is_error and not gateway.calls
    assert "cmd" in texts(result)[0] and "local stop" in texts(result)[0]


async def test_a_tool_outside_the_grant_is_refused_without_reaching_the_gateway() -> None:
    gateway = FakeGateway()
    async with connect("agent:reader", gateway) as client:
        result = await client.call_tool(
            "nm_artifact", {"action": "status", "digest": "sha256:" + "0" * 64}
        )
    assert result.is_error and result.structured_content is not None
    assert result.structured_content["refused"]["bound"] == ["observe"]
    assert gateway.calls == []


async def test_invalid_arguments_name_the_field_and_send_nothing() -> None:
    gateway = FakeGateway()
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool("nm_request", {**REQUEST, "expires_ms": 90000})
    assert result.is_error and result.structured_content is None
    assert texts(result) == [
        "Invalid arguments for nm_request at expires_ms: 90000 is greater than the maximum of "
        "60000. Nothing was sent; fix the arguments and call again."
    ]
    assert gateway.calls == []


async def test_an_unknown_tool_is_a_protocol_error() -> None:
    async with connect("agent:act", FakeGateway()) as client:
        with pytest.raises(MCPError, match="Unknown tool nm_teleport"):
            await client.call_tool("nm_teleport", {})


async def test_a_gateway_answer_outside_the_schema_is_withheld_with_no_resend() -> None:
    gateway = FakeGateway()
    gateway.answer = {"cmd": "c8", "state": "completed"}
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool("nm_request", REQUEST)
    assert result.is_error and result.structured_content is None
    (text,) = texts(result)
    assert "does not match nm_request.result.json" in text
    assert "read nm_observe mode=command with cmd c8" in text.replace("Read", "read")
    assert "do not send the request again" in text


async def test_a_gateway_error_on_a_command_read_is_a_tool_error() -> None:
    async with connect("agent:act", FakeGateway()) as client:
        result = await client.call_tool("nm_observe", {"mode": "command", "cmd": "nope"})
    assert result.is_error and texts(result) == [
        "The gateway gave no valid answer: no request with cmd nope. "
        "If this was a stop, use the local stop immediately. "
        "Check the original command ID and gateway. Retry only the lookup."
    ]


async def test_a_refusal_from_a_tool_without_effects_is_still_a_tool_error() -> None:
    gateway = FakeGateway()
    gateway.widen("agent:act", "build")
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool(
            "nm_artifact",
            {
                "action": "install",
                "digest": "sha256:" + "a" * 64,
                "approval": "approval:x",
                "target": THING,
            },
        )
    assert (
        result.is_error
        and "Next: ask the owner; only the console can change this." in texts(result)[1]
    )


def _state(gateway: FakeGateway) -> tuple[Any, ...]:
    return (gateway.rev, len(gateway.outcomes), len(gateway.effects), len(gateway.latched))


READS: dict[str, dict[str, Any]] = {
    "nm_describe": {},
    "nm_observe": {"mode": "snapshot"},
    "nm_evidence": {"handle": record("evidence-result")["handle"]},
}


@pytest.mark.parametrize("name", [spec.name for spec in TOOLS if spec.annotations.read_only_hint])
async def test_a_read_only_tool_changes_nothing(name: str) -> None:
    gateway = FakeGateway()
    gateway.widen("agent:act", "evidence")
    before = _state(gateway)
    async with connect("agent:act", gateway) as client:
        result = await client.call_tool(name, READS[name])
    assert not result.is_error and _state(gateway) == before


async def test_only_nm_request_is_marked_destructive_and_it_alone_makes_effects() -> None:
    destructive = [spec.name for spec in TOOLS if spec.annotations.destructive_hint]
    assert destructive == ["nm_request"]
    assert all(spec.annotations.idempotent_hint for spec in TOOLS)
