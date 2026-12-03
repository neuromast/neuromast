"""A simulated Neuromast session driven by newline-delimited JSON-RPC over stdio."""

import json
import socket
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import anyio
import pytest
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream

from neuromast.gateway.authority import Service
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import system_clock
from neuromast.owner import setup
from neuromast.wiring import AUTHORITY

SRC = Path(__file__).resolve().parents[2]
DESCRIPTIONS = SRC / "neuromast" / "mcp" / "descriptions.json"
PROTOCOL_VERSION = "2025-11-25"


@pytest.fixture
def catalogue_home(tmp_path: Path) -> Path:
    # The simulator starts its authority on a filesystem socket under /tmp.
    with (
        TemporaryDirectory(prefix="nm-", dir="/tmp") as directory,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe,
    ):
        try:
            probe.bind(str(Path(directory) / "probe"))
        except PermissionError:
            pytest.skip("sandbox denies the simulator's Unix authority socket bind")

    home = tmp_path / "sim"
    setup(home)
    # Provision all tool scopes in the temporary simulator's act grant.
    with closing(Service(home / AUTHORITY, system_clock)) as service:
        grants = service.handle({"op": "grants"})["grants"]
        (act,) = (grant for grant in grants if "act" in grant["scopes"])
        act["scopes"] = sorted(set(act["scopes"]) | {"evidence", "build"})
        service.put_grant(act | {"digest": record_digest(act)})
    return home


async def _send(process: Process, message: dict[str, Any]) -> None:
    assert process.stdin is not None
    await process.stdin.send(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")


async def _request(
    process: Process,
    lines: BufferedByteReceiveStream,
    request_id: int,
    method: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    await _send(process, {"id": request_id, "method": method, "params": params})
    while True:
        response: dict[str, Any] = json.loads(await lines.receive_until(b"\n", 1 << 20))
        assert response["jsonrpc"] == "2.0"
        if "id" not in response and response.get("method", "").startswith("notifications/"):
            continue
        assert response["id"] == request_id, response
        assert "error" not in response, response
        return response["result"]


@pytest.mark.anyio
async def test_a_raw_stdio_client_reads_and_gets_an_over_limit_dry_run_receipt(
    catalogue_home: Path,
) -> None:
    descriptions: dict[str, Any] = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
    expected_names = {name for name in descriptions if not name.startswith("$")}
    command = ["neuromast", "serve", "--sim", "--act", "--home", str(catalogue_home)]

    with anyio.fail_after(15):
        async with await anyio.open_process(command, cwd=SRC, stderr=None) as process:
            assert process.stdout is not None
            lines = BufferedByteReceiveStream(process.stdout)
            initialized = await _request(
                process,
                lines,
                1,
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "raw-stdio-test", "version": "1"},
                },
            )
            assert initialized["protocolVersion"] == PROTOCOL_VERSION
            assert initialized["serverInfo"]["name"] == "neuromast"
            assert "tools" in initialized["capabilities"]
            await _send(process, {"method": "notifications/initialized"})

            listed = await _request(process, lines, 2, "tools/list", {})
            names = [tool["name"] for tool in listed["tools"]]
            assert len(names) == len(expected_names) == 8, names
            assert set(names) == expected_names

            read = await _request(
                process, lines, 3, "tools/call", {"name": "nm_describe", "arguments": {}}
            )
            assert read.get("isError", False) is False, read
            card = read["structuredContent"]
            assert card["simulated"] is True
            (plant,) = card["things"]
            assert "lamp" in plant["refs"]

            refused = await _request(
                process,
                lines,
                4,
                "tools/call",
                {
                    "name": "nm_request",
                    "arguments": {
                        "action": "dry_run",
                        "target": f"{plant['id']}/lamp",
                        "args": {"for_ms": 900},
                        "cmd": "wire-over-limit",
                    },
                },
            )
            assert refused["isError"] is True
            outcome = refused["structuredContent"]
            assert outcome["cmd"] == "wire-over-limit"
            refusal = outcome["refused"]
            assert refusal["dry"] is True
            assert refusal["reason"] == "out_of_range"
            assert (refusal["field"], refusal["value"], refusal["bound"], refusal["unit"]) == (
                "for_ms",
                900,
                500,
                "ms",
            )
            receipt: str = outcome["receipt"]
            assert receipt.startswith("rcpt:") and receipt.removeprefix("rcpt:").isdecimal()
            assert outcome["journal_rev"] > 0

            assert process.stdin is not None
            await process.stdin.aclose()
            assert await process.wait() == 0
