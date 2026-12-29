"""Run the connection a local owner can hand to an agent. No configuration file is edited."""

import json
import sys
import tomllib
from pathlib import Path
from typing import Any

import mcp
import pytest
from mcp.client.stdio import StdioServerParameters

from neuromast.fleet import Fleet
from neuromast.fleet.cli import initialize_demo, main
from neuromast.fleet.server import PREFIX, PROPOSE, READ_ONLY, TOOLS


def config(home: Path, capture: pytest.CaptureFixture[str], *args: str) -> str:
    assert main(["--home", str(home), "config", *args]) == 0
    result = capture.readouterr()
    assert not result.err
    return result.out


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("kind", "flags", "tools"),
    [
        ("codex", [], READ_ONLY),
        ("mcp", ["--access", "propose"], PROPOSE),
        ("codex", ["--access", "operate", "--supervise"], frozenset(TOOLS)),
    ],
)
async def test_generated_connection_works_outside_the_project(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    flags: list[str],
    tools: frozenset[str],
) -> None:
    home = tmp_path / '温室 "my station" \\o $ %'
    initialize_demo(home, run=False)
    source = config(home, capsys, kind, "--name", "zero", *flags)
    params: dict[str, Any]
    if kind == "codex":
        params = tomllib.loads(source)["mcp_servers"]["zero"]
        assert params["tool_timeout_sec"] >= 900 and params["startup_timeout_sec"] >= 60
    else:
        params = json.loads(source)["mcpServers"]["zero"]
    assert params["command"] == sys.executable
    assert params["args"][:3] == ["-I", "-m", "neuromast.cli"]
    assert str(home.resolve()) in params["args"]
    assert not any(name in source for name in ("site.json", "token", "approve", "sha256:"))
    # A caller's working directory cannot override the installed package.
    (tmp_path / "neuromast.py").write_text("raise AssertionError('wrong module')")
    async with mcp.Client(
        StdioServerParameters(command=params["command"], args=params["args"], cwd=tmp_path)
    ) as client:
        assert {t.name for t in (await client.list_tools()).tools} == {PREFIX + n for n in tools}
        status = (await client.call_tool(PREFIX + "status", {})).structured_content
        assert status and status["watching"] == ("--supervise" in flags)
        assert not status["running"]
    with Fleet(home) as fleet:
        assert not fleet.status()["watching"]
        assert [event["action"] for event in fleet.history()] == ["plan"]


def test_user_unit_escapes_paths_and_keeps_readings_out_of_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    home = Path('shed "one" $USER %h \\')
    initialize_demo(home, run=False)
    text = config(home, capsys, "systemd")
    assert text.startswith("[Unit]\n")
    assert "StandardOutput=null" in text and "UMask=0077" in text
    assert "NoNewPrivileges=yes" in text and "Restart=on-failure" in text
    assert f'ExecStart="{sys.executable}" "-I" "-m" "neuromast.cli"' in text
    assert (
        '"--home" ' + json.dumps(str(home.resolve())).replace("$", "$$").replace("%", "%%") in text
    )
    assert '"watch"\n' in text
    assert "serve" not in text and "approve" not in text
    assert list(tmp_path.iterdir()) == [home.resolve()]


@pytest.mark.parametrize(
    "args",
    [
        ["codex", "--name", "name]\n[tools"],
        ["mcp", "--supervise"],
        ["codex", "--access", "propose", "--supervise"],
        ["systemd", "--access", "operate"],
        ["systemd", "--supervise"],
        ["systemd", "--name", "zero"],
    ],
)
def test_invalid_configs_have_no_partial_output(
    args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    initialize_demo(tmp_path, run=False)
    assert main(["--home", str(tmp_path), "config", *args]) == 1
    output = capsys.readouterr()
    assert not output.out and "error" in json.loads(output.err)


def test_config_requires_an_initialized_site_and_single_line_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "station\n[Unit]"
    for stage in ("missing", "invalid_path"):
        if stage == "invalid_path":
            initialize_demo(home, run=False)
        assert main(["--home", str(home), "config", "systemd"]) == 1
        output = capsys.readouterr()
        assert not output.out and "error" in json.loads(output.err)


def test_repeated_tool_lists_share_only_schema_templates(tmp_path: Path) -> None:
    from unittest.mock import patch

    from neuromast.fleet.server import Status, Surface

    operator = Surface(tmp_path, "operate")
    with patch.object(Status, "model_json_schema", wraps=Status.model_json_schema) as built:
        first = {tool.name: tool for tool in operator.listed()}
        first[PREFIX + "status"].input_schema["properties"].clear()
        first[PREFIX + "deploy"].input_schema["properties"].clear()
        again = {tool.name: tool for tool in operator.listed()}
        reader = {tool.name: tool for tool in Surface(tmp_path).listed()}
        assert built.call_count <= 1
    assert "revision" in again[PREFIX + "deploy"].input_schema["properties"]
    assert "since" in reader[PREFIX + "status"].input_schema["properties"]
    assert set(reader) == {PREFIX + name for name in READ_ONLY}
