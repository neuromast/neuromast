"""Real stdio clients get one JSON-RPC response per recoverable malformed request."""

import json
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from mcp_types import INVALID_PARAMS, INVALID_REQUEST, PARSE_ERROR

from neuromast.fleet import Site, initialize


@pytest.mark.anyio
@pytest.mark.parametrize("surface", ["gateway", "fleet"])
async def test_malformed_request_does_not_stall_the_session(surface: str, tmp_path: Path) -> None:
    if surface == "gateway":
        cmd = [sys.executable, str(Path(__file__).with_name("serve_fake.py")), "token-act"]
        tool, args = "nm_observe", {"mode": "snapshot"}
    else:
        home = tmp_path / "home"
        initialize(
            home, Site.model_validate({"version": 1, "devices": {"host": {"kind": "linux"}}})
        )
        cmd = [sys.executable, "-m", "neuromast.cli", "fleet", "--home", str(home), "serve"]
        tool, args = "nm_fleet_inventory", {}

    with anyio.fail_after(45):
        async with await anyio.open_process(cmd, stderr=None) as process:
            assert process.stdout is not None and process.stdin is not None
            lines = BufferedByteReceiveStream(process.stdout)
            stdin = process.stdin

            async def send(**frame: Any) -> None:
                await stdin.send(json.dumps({"jsonrpc": "2.0", **frame}).encode() + b"\n")

            async def receive(
                identifier: str | int | None, code: int | None = None
            ) -> dict[str, Any]:
                with anyio.fail_after(15):
                    msg: dict[str, Any] = json.loads(await lines.receive_until(b"\n", 1 << 20))
                assert msg["jsonrpc"] == "2.0" and msg["id"] == identifier, msg
                if code is not None:
                    assert msg["error"]["code"] == code and msg["error"]["message"]
                    assert "private" not in str(msg["error"])
                return msg

            # The SDK has not yet selected a protocol era. The client still needs a reply.
            await send(id=0, method="tools/call", params=[{"id": "nested", "path": "/private"}])
            await receive(0, INVALID_PARAMS)
            hello = {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "recovery", "version": "1"},
            }
            await send(id=1, method="initialize", params=hello)
            assert "tools" in (await receive(1))["result"]["capabilities"]
            await send(method="notifications/initialized")
            # Neither malformed notifications nor response messages should get replies.
            await send(method="notifications/cancelled", params=[])
            await send(id="reply", result="bad")
            await stdin.send(b'{"id":"version","method":"tools/list"}\n')
            await receive("version", INVALID_REQUEST)
            await send(id="shape", method="tools/list", params=3)
            await receive("shape", INVALID_PARAMS)
            await stdin.send(b'{"id":"private",\n')
            await receive(None, PARSE_ERROR)
            # A valid envelope with invalid method-specific arguments is still SDK territory.
            await send(id=2, method="tools/call", params={"name": tool, "arguments": []})
            await receive(2, INVALID_PARAMS)
            await send(id=3, method="tools/list", params={})
            assert tool in {entry["name"] for entry in (await receive(3))["result"]["tools"]}
            await send(id=4, method="tools/call", params={"name": tool, "arguments": args})
            result = (await receive(4))["result"]
            assert result["structuredContent"] and not result.get("isError", False)
            await stdin.aclose()
            assert await process.wait() == 0
