"""`neuromast serve` over real stdio, as Claude Code drives it: handshake, tools, a channel push."""

import json
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream

pytestmark = pytest.mark.anyio

SCRIPT = Path(__file__).with_name("serve_fake.py")


async def send(process: Process, message: dict[str, Any]) -> None:
    assert process.stdin is not None
    await process.stdin.send(json.dumps(message).encode() + b"\n")


async def receive(lines: BufferedByteReceiveStream) -> dict[str, Any]:
    with anyio.fail_after(10):
        return json.loads(await lines.receive_until(b"\n", 1 << 20))


async def test_a_session_lists_tools_calls_describe_and_is_pushed_the_new_note() -> None:
    async with await anyio.open_process([sys.executable, str(SCRIPT), "token-act"]) as process:
        assert process.stdout is not None
        lines = BufferedByteReceiveStream(process.stdout)
        client = {"name": "test", "version": "0"}
        hello: dict[str, Any] = {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": client,
        }
        await send(process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": hello})
        init = await receive(lines)
        await send(process, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        await send(process, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = await receive(lines)
        call: dict[str, Any] = {"name": "nm_describe", "arguments": {}}
        await send(process, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": call})
        described, pushed = await receive(lines), await receive(lines)
        if "id" not in described:
            described, pushed = pushed, described
        assert process.stdin is not None
        await process.stdin.aclose()
        with anyio.fail_after(10):
            assert await process.wait() == 0
    result = init["result"]
    assert result["capabilities"]["experimental"] == {"claude/channel": {}}
    assert "nm_describe first" in result["instructions"] and "<channel" in result["instructions"]
    assert [t["name"] for t in listed["result"]["tools"]][:2] == ["nm_describe", "nm_observe"]
    assert described["result"]["structuredContent"]["site"] == "bench"
    assert pushed["method"] == "notifications/claude/channel"
    assert pushed["params"]["meta"]["kind"] == "wake"


async def test_a_token_that_names_no_principal_stops_the_server() -> None:
    result = await anyio.run_process([sys.executable, str(SCRIPT), "wrong"], check=False)
    assert result.returncode != 0
    assert b"the stdio token names no principal" in result.stderr
