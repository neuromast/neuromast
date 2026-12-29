"""Exercise both agents' protocols against real stdio processes and temporary local sites."""

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import mcp
import mcp_types as types
import pytest
from mcp.client.stdio import StdioServerParameters

from neuromast.cli import main
from neuromast.fleet import Fleet, cycle
from neuromast.fleet.overview import render
from neuromast.fleet.schema import Obj
from neuromast.fleet.server import PREFIX, PROPOSE, TOOLS, Surface

from .test_runtime import candidate, demo, setup


def local(*args: str) -> mcp.Client:
    return mcp.Client(
        StdioServerParameters(command=sys.executable, args=["-m", "neuromast.cli", *args])
    )


async def invoke(client: mcp.Client, name: str, *, error: bool = False, **args: Any) -> Obj:
    reply = await client.call_tool(PREFIX + name, args)
    assert bool(reply.is_error) == error, reply.content
    assert reply.structured_content is not None
    assert isinstance(reply.content[0], types.TextContent)
    assert json.loads(reply.content[0].text) == reply.structured_content
    return dict(reply.structured_content)


@pytest.mark.anyio
async def test_propose_stage_but_never_activate_even_with_an_exact_revision(tmp_path: Path) -> None:
    setup(tmp_path)
    command = ["fleet", "--home", str(tmp_path), "serve"]
    async with local(*command, "--propose") as client:
        assert {t.name for t in (await client.list_tools()).tools} == {PREFIX + n for n in PROPOSE}
        assert (await invoke(client, "inventory"))["access"] == "propose"
        bad = demo("program")
        bad["steps"]["raw"]["device"] = "window"
        refused = await invoke(client, "plan", error=True, program=bad)
        assert refused["error"] == "invalid_program" and "window" in refused["message"]
        assert refused["next"] == "read_inventory_then_fix_program"
        proposal = await invoke(client, "plan", program=demo("program"))
        rev = proposal["revision"]
        assert (await invoke(client, "preflight", revision=rev))["next"] == "deploy"
        refusal = await invoke(client, "deploy", error=True, revision=rev)
        assert refusal["error"] == "access_denied"
        assert (await invoke(client, "status"))["active"] is None
    async with local(*command, "--operate") as first, local(*command, "--operate") as second:
        base = await invoke(first, "status")
        assert (await invoke(first, "status", since=base["view"]))["unchanged"]
        other = await invoke(second, "plan", program=candidate("other").model_dump())
        state = proposal["state_id"]
        assert other["state_id"] == state
        activated = await invoke(first, "deploy", revision=rev, if_state=state)
        lost = await invoke(first, "history", receipt=state)
        assert lost["outcome"] == "ok" and lost["completed"] == activated["seq"]
        old = await invoke(first, "deploy", revision=rev, if_state=state)
        assert old["outcome"] == "recorded" and "facts" not in old
        refusal = await invoke(
            second, "deploy", revision=other["revision"], if_state=state, error=True
        )
        assert refusal["error"] == "state_changed"
        missing = await invoke(second, "deploy", revision=other["revision"], error=True)
        assert missing["error"] == "state_changed"
        recent = await invoke(first, "history", after=base["cursor"])
        assert [event["action"] for event in recent["events"]] == ["plan", "started", "deploy"]
        assert (await invoke(first, "history", after="a" * 32 + ".0"))["gap"]
        assert (await invoke(first, "status", since=base["view"]))["active"] == rev
        reviewed = await invoke(second, "review", revision=other["revision"])
        assert reviewed["changes"]["base"] == rev
        second_change = await invoke(
            second, "deploy", revision=other["revision"], if_state=reviewed["state_id"]
        )
        await invoke(first, "rollback", revision=rev, if_state=second_change["state_id"])
        assert (await invoke(second, "status"))["active"] == rev


@pytest.mark.anyio
async def test_single_connection_keeps_each_site_and_its_stop_separate(tmp_path: Path) -> None:
    args = ["serve", "--sim", "--act", "--no-channel", "--home", str(tmp_path / "gateway")]
    async with local(*args, "--fleet-demo") as client:
        listed = {t.name for t in (await client.list_tools()).tools}
        assert {"nm_describe", "nm_request", "nm_observe"} <= listed
        assert {nm for nm in listed if nm.startswith(PREFIX)} == {PREFIX + n for n in TOOLS}
        assert (await client.call_tool("nm_fleet_approve", {})).is_error
        card: Obj = dict((await client.call_tool("nm_describe", {})).structured_content or {})
        lamp = card["things"][0]["id"] + "/lamp"
        inventory = await invoke(client, "inventory")
        assert inventory["devices"]["room"]["kind"] == "fixture"
        plan = await invoke(client, "plan", program=demo("program"))
        rev = plan["revision"]
        loss = await invoke(client, "replay", revision=rev, readings={"raw": None, "warmth": 26})
        assert loss["facts"]["advice"]["state"] == "unknown"
        result = await invoke(client, "deploy", revision=rev, if_state=plan["state_id"])
        assert result["facts"]["advice"]["simulated"]
        dry = {"action": "dry_run", "target": lamp, "args": {"for_ms": 900}, "cmd": "over"}
        refusal: Obj = dict((await client.call_tool("nm_request", dry)).structured_content or {})
        assert refusal["refused"]["reason"] == "out_of_range"
        assert not (await invoke(client, "stop"))["running"]
        stop = {"action": "stop", "scope": lamp, "cmd": "device-stop"}
        stopped = (await client.call_tool("nm_request", stop)).structured_content
        assert stopped and stopped["latched"] and stopped["state"] == "safe"
        assert (await invoke(client, "status"))["health"] == "stopped"
    async with local(*args) as client:
        assert all(not t.name.startswith(PREFIX) for t in (await client.list_tools()).tools)
    assert not list(tmp_path.rglob("fleet.sqlite"))


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--gateway", "here:local", "--fleet-demo"], "--sim"),
        (["--sim", "--fleet-home", "elsewhere"], "--fleet-demo"),
        (["--sim", "--fleet-access", "operate"], "--fleet-home"),
        (["--sim", "--fleet-demo", "--http", "127.0.0.1:8811"], "stdio"),
    ],
)
def test_refuse_mixed_permissions_before_starting(
    args: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["serve", *args]) == 1
    assert message in capsys.readouterr().err


def test_receipt_of_an_unsuccessful_deploy_never_becomes_a_success(tmp_path: Path) -> None:
    setup(tmp_path)
    surface = Surface(tmp_path, "operate")
    with Fleet(tmp_path) as fleet:
        plan = fleet.plan(candidate())
        args = {"revision": plan["revision"], "if_state": plan["state_id"]}
        with patch.object(cycle, "classify", side_effect=ValueError):
            outcome = surface.call("nm_fleet_deploy", args)
            assert outcome.is_error
        again = surface.call("nm_fleet_deploy", args)
        assert again.is_error and again.structured_content
        assert again.structured_content["outcome"] == "recorded"
        assert fleet.status()["active"] is None


def test_show_escapes_device_text_and_unknown_is_never_zero(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        fleet.deploy(fleet.plan(candidate())["revision"])
        status = fleet.status()
        status["last"]["facts"]["raw"]["unit"] = "\x1b[31m\n"
        status["last"]["facts"]["warmth"]["value"] = "\r\x01" * 51
        shown = render(status)
        assert "\x1b" not in shown and "\\u001b" in shown
        assert "\x01" not in shown and "\\u0001" in shown
        assert "inspect_pot" in shown and "simulated" in shown
        fleet.stop()
        assert "unknown" in render(fleet.status())


@pytest.mark.anyio
async def test_session_watcher_samples_until_eof_and_is_exclusive(tmp_path: Path) -> None:
    import anyio

    from neuromast.fleet import Program, Site, initialize

    initialize(tmp_path, Site.model_validate(demo("site") | {"min_interval_s": 1}))
    with Fleet(tmp_path) as owner:
        fast = Program.model_validate(demo("program") | {"interval_s": 1})
        prepared = owner.plan(fast)
        command = ["fleet", "--home", str(tmp_path), "serve", "--operate", "--supervise"]
        async with local(*command) as client:
            assert (await invoke(client, "status"))["watching"]
            with pytest.raises(ValueError, match="already watches"), owner.supervisor():
                pytest.fail("the connection already owns the watcher")
            await invoke(
                client, "deploy", revision=prepared["revision"], if_state=prepared["state_id"]
            )
            # No sample requests or polls are needed to drive the watcher.
            with anyio.fail_after(12):
                while owner.history(1)[0]["action"] != "run":
                    await anyio.sleep(0.1)
            sample = owner.history(1)[0]["result"]
            assert sample["outcome"] == "ok"
            assert sample["facts"]["advice"]["simulated"]
            # A sample must never have been written into the client's JSON-RPC stream.
            assert (await invoke(client, "status"))["watching"]
        assert not owner.status()["watching"]
        assert owner.status()["running"]
        assert owner.stop()["running"] is False


def test_read_only_and_proposal_sessions_cannot_start_a_watcher(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setup(tmp_path)
    for args in ([], ["--propose"]):
        assert main(["fleet", "--home", str(tmp_path), "serve", "--supervise", *args]) == 1
        assert "--operate" in capsys.readouterr().err
    with Fleet(tmp_path) as site:
        assert not site.history()
