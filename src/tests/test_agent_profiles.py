"""Exercise profile commands and initial reads against local simulations, without host CLIs."""

import json
import sys
import tomllib
from pathlib import Path
from typing import Any

import mcp
import pytest
from mcp.client.stdio import StdioServerParameters

from neuromast.agent.cli import main
from neuromast.agent.profiles import HOSTS, setup
from neuromast.fleet import Fleet, Site, initialize
from neuromast.fleet.cli import initialize_demo
from neuromast.fleet.server import PREFIX, PROPOSE, READ_ONLY, TOOLS


def _server(profile: dict[str, Any]) -> dict[str, Any]:
    name = "neuromast_fleet" if profile["target"] == "fleet" else "neuromast"
    config = profile["config"]
    if profile["host"] == "codex":
        assert profile["config_format"] == "toml"
        return tomllib.loads(config)["mcp_servers"][name]
    assert profile["config_format"] == "mcpServers"
    server = config["mcpServers"][name]
    if profile["host"] == "claude-code":
        assert profile["register_argv"] == [
            "claude",
            "mcp",
            "add",
            name,
            "--",
            server["command"],
            *server["args"],
        ]
    else:
        assert "register_argv" not in profile
    return server


async def _read(
    profile: dict[str, Any], tmp_path: Path, expected: set[str]
) -> list[dict[str, Any]]:
    server = _server(profile)
    params = StdioServerParameters(
        command=server["command"], args=server["args"], cwd=tmp_path, env={"HOME": str(tmp_path)}
    )
    answers: list[dict[str, Any]] = []
    async with mcp.Client(params, read_timeout_seconds=30) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == expected
        for call in profile["first_read"]:
            reply = await client.call_tool(call["name"], call["arguments"])
            assert not reply.is_error and reply.structured_content
            answers.append(dict(reply.structured_content))
    return answers


def test_local_profiles_are_read_only_and_only_claude_code_offers_a_channel() -> None:
    assert set(HOSTS) == {
        "dots",
        "claude",
        "claude-duet",
        "duet",
        "claude-code",
        "codex",
        "grokbot",
        "muse",
        "openclaw",
        "mcp",
    }
    for host in set(HOSTS) - {"dots"}:
        profile = json.loads(json.dumps(setup(host)))
        assert profile["target"] == "simulator" and profile["transport"] == "stdio"
        assert profile["access"] == "read" and not profile["supervise"]
        server = _server(profile)
        assert server["command"] == sys.executable
        args = ["-I", "-m", "neuromast.cli", "serve", "--sim"]
        if host != "claude-code":
            args.append("--no-channel")
        assert server["args"] == args
        wake = profile["wake"]
        assert wake["mode"] == ("channel" if host == "claude-code" else "poll")
        assert "cursor" in wake["fallback"] and not wake["delivery_is_run"]
        assert wake["local_wait"][3:5] == ["--sim-home", str(Path.home() / ".neuromast" / "sim")]
        if host not in ("codex", "claude-code"):
            assert "if your client supports" in profile["instructions"][0]


@pytest.mark.parametrize("host", ["codex", "claude-code", "mcp", "dots"])
def test_cli_config_output_contains_only_the_settings(
    host: str, capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    args = ["setup", host]
    if host == "dots":
        args += ["--url", "https://edge.example/mcp"]
    assert main(args) == 0
    bundle = json.loads(capsys.readouterr().out)
    assert main([*args, "--format", "config"]) == 0
    output = capsys.readouterr()
    settings = output.out.rstrip() if host == "codex" else json.loads(output.out)
    assert not output.err and settings == bundle["config"]
    assert not list(tmp_path.iterdir())


def test_cli_refuses_a_credential_in_the_endpoint_without_partial_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["setup", "dots", "--url", "https://edge.example/mcp?key=PRIVATE"]) != 0
    output = capsys.readouterr()
    assert not output.out and "PRIVATE" not in output.err and "--url" in output.err


@pytest.mark.anyio
@pytest.mark.parametrize("host", ["claude-code", "codex"])
async def test_first_read_works_outside_the_checkout(host: str, tmp_path: Path) -> None:
    (tmp_path / "neuromast.py").write_text("raise AssertionError('unexpected import')")
    card, grant, routes, snapshot = await _read(
        setup(host), tmp_path, {"nm_describe", "nm_observe"}
    )
    assert card["simulated"] and grant["grant"]["scopes"] == ["observe"]
    assert routes["routes"] == []
    assert snapshot["cursor"] and snapshot["facts"]
    assert all(f["simulated"] and f["state"] == "fresh" for f in snapshot["facts"])


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("host", "access", "supervise", "tools"),
    [
        ("mcp", "read", False, READ_ONLY),
        ("claude-code", "propose", False, PROPOSE),
        ("codex", "operate", True, frozenset(TOOLS)),
    ],
)
async def test_fleet_connection_preserves_access_without_activating_the_staged_program(
    tmp_path: Path, host: str, access: str, supervise: bool, tools: frozenset[str]
) -> None:
    home = tmp_path / '温室 "one" $ %'
    initialize_demo(home, run=False)
    profile = setup(host, home, access, supervise)
    assert profile["target"] == "fleet" and profile["wake"]["mode"] == "poll"
    assert "nm_fleet_history" in profile["wake"]["fallback"]
    assert profile["wake"]["local_wait"][3:5] == ["--home", str(home.resolve())]
    assert profile["wake"]["owner_run"] == [
        "neuromast",
        "agent",
        "run",
        "--home",
        str(home.resolve()),
        "--state",
        "PRIVATE_TURN_INBOX",
        "--runner",
        "OWNER_PROGRAM",
        "SHA256",
        "--once",
    ]
    assert profile["wake"]["turn_receipt"] == [
        "neuromast",
        "agent",
        "receipt",
        "--state",
        "PRIVATE_TURN_INBOX",
    ]
    assert str(home.resolve()) in _server(profile)["args"]
    inventory, status = await _read(profile, tmp_path, {PREFIX + name for name in tools})
    assert inventory["access"] == access
    assert status["watching"] == supervise and not status["running"]
    with Fleet(home) as fleet:
        assert not fleet.status()["watching"]
        assert [event["action"] for event in fleet.history()] == ["plan"]


def test_printing_a_profile_reads_only_the_private_inventory(tmp_path: Path) -> None:
    home = tmp_path / "fleet"
    with pytest.raises(ValueError, match="--home"):
        setup("mcp", home)
    assert not home.exists()
    initialize(
        home, Site.model_validate({"version": 1, "devices": {"private_binding": {"kind": "linux"}}})
    )
    site = home / "site.json"
    profile = setup("muse", home)
    assert "private_binding" not in json.dumps(profile)
    assert list(home.iterdir()) == [site]
    site.chmod(0o644)
    with pytest.raises(ValueError, match="private fleet"):
        setup("mcp", home)
    site.chmod(0o600)
    site.write_text('{"version": 1, "devices": {"private_binding": {}}}')
    with pytest.raises(ValueError, match=r"site\.json") as error:
        setup("mcp", home)
    assert "private_binding" not in str(error.value)
    assert list(home.iterdir()) == [site]


@pytest.mark.parametrize("url", ["https://edge.example/mcp", "https://Host.example:8443/mcp"])
def test_dots_has_endpoint_metadata_and_no_registration_or_local_command(url: str) -> None:
    profile = setup("dots", url=url)
    assert profile["target"] == "remote" and profile["transport"] == "streamable-http"
    assert profile["config_format"] == "endpoint" and profile["config"] == {"url": url}
    assert profile["access"] == "read" and "register_argv" not in profile
    wake = profile["wake"]
    assert wake["mode"] == "webhook" and wake["registration"] == "unverified"
    assert "local_wait" not in wake
    assert not wake["delivery_is_run"] and "webhook-id" in " ".join(wake["requirements"])
    assert "cursor" in wake["fallback"] and "loopback" in profile["instructions"][0]


@pytest.mark.parametrize(
    "url",
    [
        None,
        "http://edge.example/mcp",
        "https://edge.example",
        "https://localhost/mcp",
        "https://edge.localhost/mcp",
        "https://127.0.0.1/mcp",
        "https://[::1]/mcp",
        "https://edge..example/mcp",
        "https://edge.example:0/mcp",
        "https://edge.example:65536/mcp",
        "https://edge.example:/mcp",
        "https://user:PRIVATE@edge.example/mcp",
        "https://edge.example/mcp?key=PRIVATE",
        "https://edge.example/mcp#PRIVATE",
        "https://edge.example/PRIVATE/mcp",
        "https://edge.example/mcp\n",
    ],
)
def test_invalid_endpoint_is_never_echoed(url: str | None) -> None:
    with pytest.raises(ValueError, match="--url") as error:
        setup("dots", url=url)
    assert "PRIVATE" not in str(error.value)


def test_invalid_combinations_cannot_grant_another_access_mode(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="host"):
        setup("unknown")
    with pytest.raises(ValueError, match="choose read"):
        setup("mcp", tmp_path, "admin")
    with pytest.raises(ValueError, match="--home"):
        setup("claude-code", access="operate")
    with pytest.raises(ValueError, match="--supervise"):
        setup("codex", tmp_path, access="propose", supervise=True)
    with pytest.raises(ValueError, match="--url"):
        setup("duet", url="https://edge.example/mcp")
    with pytest.raises(ValueError, match="--home"):
        setup("dots", tmp_path, url="https://edge.example/mcp")
