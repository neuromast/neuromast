"""Read the simulated plant over raw MCP stdio, without an MCP SDK."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

messages = Path(__file__).with_name("read_stdio.jsonl").read_text().splitlines()

with (
    TemporaryDirectory() as home,
    subprocess.Popen(
        [
            sys.executable,
            "-m",
            "neuromast.cli",
            "serve",
            "--sim",
            "--no-channel",
            "--home",
            str(Path(home) / "sim"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as server,
):
    assert server.stdin is not None and server.stdout is not None
    for message in messages:
        request = json.loads(message)
        server.stdin.write(message + "\n")
        server.stdin.flush()
        if "id" not in request:
            continue
        response = json.loads(server.stdout.readline())
        assert response["id"] == request["id"] and "error" not in response, response
        result = response["result"]
        if request["method"] == "initialize":
            assert result["serverInfo"]["name"] == "neuromast"
        if request["method"] == "tools/list":
            names = [tool["name"] for tool in result["tools"]]
            assert names == ["nm_describe", "nm_observe"]
            print("tools:", *names)
        if request["method"] == "tools/call":
            assert result["isError"] is False
            soil = next(
                fact for fact in result["structuredContent"]["facts"] if fact["fact"] == "soil_raw"
            )
            assert soil["simulated"] is True and soil["state"] == "fresh"
            print("fact:", soil["fact"], soil["state"], "simulated")
    server.stdin.close()
    assert server.wait(timeout=15) == 0
