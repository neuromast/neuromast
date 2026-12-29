"""Use the MCP response to recover a simulated watch or inspect an unconfirmed stop."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp import Client
from mcp_types import CallToolResult, TextContent

from neuromast.mcp.server import build_server
from neuromast.wiring import Local, Opened

from .rig import AGENT, LAMP, READER, Rig, record

pytestmark = pytest.mark.anyio


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Local]:
    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)  # The gateway thread closes its own connections.
        rig.gateway.tick()
        rig.cable.lose.add("stop")
        return rig.gateway, rig.close

    local = Local(opener, {})
    try:
        yield local
    finally:
        local.close()


def advice(reply: CallToolResult) -> str:
    _, hint = reply.content
    assert isinstance(hint, TextContent)
    return hint.text


async def test_a_changed_watch_requires_review_and_replay_on_the_same_rule(gateway: Local) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        tool = "nm_objective"
        proposal = record("objective-propose-call.json")
        first = (await client.call_tool(tool, proposal)).structured_content
        assert first
        rule = first["rules"][0]
        proposal["rules"][0]["condition"]["value"] += 1
        assert not (await client.call_tool(tool, proposal)).is_error
        target = {"id": rule["id"]}
        stale = await client.call_tool(tool, {**target, "action": "arm", "digest": rule["digest"]})
        assert stale.is_error and "nm_objective action=status" in advice(stale)
        assert "cmd" not in advice(stale) and "boot" not in advice(stale)
        review = (await client.call_tool(tool, {**target, "action": "status"})).structured_content
        assert review and review["digest"] != rule["digest"]
        arm = {**target, "action": "arm", "digest": review["digest"]}
        early = await client.call_tool(tool, arm)
        assert early.is_error and "nm_objective action=test" in advice(early)
        replay = (await client.call_tool(tool, {**target, "action": "test"})).structured_content
        assert replay and replay["digest"] == review["digest"] and replay["replay"]["passed"]
        armed = (await client.call_tool(tool, arm)).structured_content
        assert armed and armed["state"] == "armed"


async def test_routine_review_and_installation_have_distinct_recovery_steps(gateway: Local) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        proposal = await client.call_tool("nm_routine", record("routine-propose-call.json"))
        routine = proposal.structured_content
        assert routine and routine["state"] == "proposed"
        changed = await client.call_tool(
            "nm_routine",
            {
                "action": "retune",
                "id": routine["id"],
                "digest": "sha256:" + "0" * 64,
                "tuned": {"value:pulse": 100},
            },
        )
        assert changed.is_error and "nm_routine action=status" in advice(changed)
        assert "nm_describe what=approvals" in advice(changed) and "cmd" not in advice(changed)
        missing = await client.call_tool(
            "nm_request",
            {
                "action": "run_routine",
                "routine": "artifact:three-blinks",
                "digest": routine["digest"],
                "cmd": "never-installed",
            },
        )
        assert missing.is_error and "installed artifact" in advice(missing)
        assert "owner" in advice(missing) and "new cmd" not in advice(missing)


async def test_a_missing_stop_target_is_distinct_from_a_missing_permission(gateway: Local) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        scope = "urn:nm:thing:0000000000000000/all"
        missing = await client.call_tool(
            "nm_request", {"action": "stop", "scope": scope, "cmd": "moved"}
        )
        assert missing.is_error and missing.structured_content
        refused = missing.structured_content["refused"]
        assert (refused["reason"], refused["field"], refused["value"]) == (
            "unsupported",
            "scope",
            scope,
        )
        text = advice(missing)
        assert "local stop" in text and "nm_describe" in text
        assert scope in text and "grant" not in text
        logged = await gateway.call(lambda core: core.journal.last("receipt", "moved"))
        assert logged and logged.body["checks"][-2:] == [
            {"check": "grant", "result": "pass"},
            {"check": "device", "result": "fail"},
        ]
    async with Client(build_server(gateway, READER)) as client:
        denied = await client.call_tool(
            "nm_request", {"action": "stop", "scope": scope, "cmd": "no-stop"}
        )
        assert denied.is_error and denied.structured_content
        assert denied.structured_content["refused"]["reason"] == "denied"
        assert "local stop" in advice(denied) and "act or stop" in advice(denied)
        assert "not installed" not in advice(denied)
        # The gateway can record even a stop denied for scope. A successful
        # observation of that refusal is not confirmation of a safe output.
        receipt = denied.structured_content["receipt"]
        assert receipt != "rcpt:none"
        readback = await client.call_tool("nm_observe", {"mode": "command", "cmd": "no-stop"})
        assert not readback.is_error and readback.structured_content
        command = readback.structured_content["command"]
        assert command["receipt"] == receipt and command["refused"]["reason"] == "denied"
        assert "local stop immediately" in advice(readback)


async def test_a_missing_command_cannot_establish_that_a_stop_reached_the_node(
    gateway: Local,
) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        readback = await client.call_tool("nm_observe", {"mode": "command", "cmd": "unseen"})
        assert not readback.is_error and readback.structured_content
        assert readback.structured_content["command"]["receipt"] == "rcpt:none"
        text = advice(readback)
        assert "Do not resend" in text
        assert text.index("local stop immediately") < text.index("original cmd")


async def test_an_unknown_stop_prioritizes_the_local_stop_before_readback(gateway: Local) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        result = await client.call_tool(
            "nm_request", {"action": "stop", "scope": LAMP, "cmd": "cut"}
        )
        assert not result.is_error and result.structured_content
        assert result.structured_content["state"] == "unknown"
        text = advice(result)
        assert text.index("local stop") < text.index("nm_observe mode=command")
        assert "Do not send cmd cut again" in text
        assert "observe permission" in text and "owner" in text
        assert f"receipt {result.structured_content['receipt']}" in text
        readback = await client.call_tool("nm_observe", {"mode": "command", "cmd": "cut"})
        assert readback.structured_content
        command = readback.structured_content["command"]
        assert command["receipt"] == result.structured_content["receipt"]
        assert command["state"] == "unknown"
        assert not readback.is_error
        assert "Do not send cmd cut again" in advice(readback)
        assert "local stop" in advice(readback)


async def test_a_missing_command_read_never_recommends_repeating_the_request(
    gateway: Local,
) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        lookup = await client.call_tool("nm_observe", {"mode": "command", "cmd": "absent"})
        assert not lookup.is_error and lookup.structured_content
        assert lookup.structured_content["command"]["refused"]["reason"] == "unsupported"
        text = advice(lookup)
        assert "original cmd" in text and "gateway" in text and "Do not resend" in text


async def test_a_lost_stop_without_a_receipt_cannot_be_verified_by_cmd(gateway: Local) -> None:
    async with Client(build_server(gateway, AGENT)) as client:
        await gateway.call(lambda core: core.journal.close())
        result = await client.call_tool(
            "nm_request", {"action": "stop", "scope": LAMP, "cmd": "cut"}
        )
        assert not result.is_error and result.structured_content
        assert result.structured_content["state"] == "unknown"
        assert result.structured_content["receipt"] == "rcpt:none"
        text = advice(result)
        assert "local stop" in text and "no receipt" in text and "owner" in text
        assert "Do not send cmd cut again" in text and "nm_observe" not in text
