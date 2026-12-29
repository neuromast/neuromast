"""A stdio process can carry two explicitly separate inventories and sets of permissions."""

from pathlib import Path
from unittest.mock import patch

import pytest
from fake_gateway import FakeGateway
from mcp import Client, MCPError

from neuromast.fleet.cli import initialize_demo
from neuromast.fleet.server import PREFIX, PROPOSE, READ_ONLY, TOOLS, Surface
from neuromast.mcp.attached import Attachment
from neuromast.mcp.seam import GatewayError
from neuromast.mcp.server import build_server

pytestmark = pytest.mark.anyio


async def visible(client: Client) -> set[str]:
    return {
        tool.name.removeprefix(PREFIX)
        for tool in (await client.list_tools()).tools
        if tool.name.startswith(PREFIX)
    }


@pytest.mark.parametrize("ceiling", ["read", "propose", "operate"])
async def test_both_owner_ceiling_and_current_grant_must_permit_a_call(
    tmp_path: Path, ceiling: str
) -> None:
    prepared = initialize_demo(tmp_path, run=False)
    gateway = FakeGateway()
    principal = "agent:reader"
    attachment = Attachment(Surface(tmp_path, ceiling))
    async with Client(build_server(gateway, principal, fleet=attachment)) as client:
        assert await visible(client) == READ_ONLY
        gateway.widen(principal, "build")
        assert (
            await visible(client)
            == {"read": READ_ONLY, "propose": PROPOSE, "operate": set(TOOLS)}[ceiling]
        )
        plan = await client.call_tool(PREFIX + "plan", {"program": prepared["program"]})
        assert plan.is_error == (ceiling == "read")
        deploy = {"revision": prepared["revision"], "if_state": prepared["state_id"]}
        result = await client.call_tool(PREFIX + "deploy", deploy)
        assert result.is_error == (ceiling != "operate")
        assert (await client.call_tool(PREFIX + "approve", {})).is_error
        gateway.grants[principal] = frozenset({"act", "observe", "stop"})
        assert (await client.call_tool(PREFIX + "stop", {})).is_error
        assert await visible(client) == READ_ONLY
        status = (await client.call_tool(PREFIX + "status", {})).structured_content
        assert status and status["running"] == (ceiling == "operate")
        gateway.grants[principal] = frozenset({"build"})
        assert (await client.call_tool(PREFIX + "status", {})).is_error
        assert not await visible(client)
        with patch.object(gateway, "scopes", side_effect=GatewayError("grant lost")):
            assert not await attachment.listed(gateway, principal)
            with pytest.raises(MCPError, match="verify permissions"):
                await client.list_tools()
            blocked = await client.call_tool(PREFIX + "inventory", {})
            assert blocked.is_error and blocked.structured_content
            assert blocked.structured_content["error"] == "grant_unknown"
        assert not gateway.effects


async def test_build_grant_lost_in_flight_prevents_activation_and_data_disclosure(
    tmp_path: Path,
) -> None:
    from neuromast.fleet import Fleet, cycle

    review = initialize_demo(tmp_path, run=False)
    gateway = FakeGateway()
    principal = "agent:reader"
    gateway.widen(principal, "build")
    ceiling = Attachment(Surface(tmp_path, "operate"))

    def revoke_during_classification(*args: object) -> str:
        gateway.grants[principal] = frozenset({"observe"})
        return "private_result"

    with patch.object(cycle, "classify", side_effect=revoke_during_classification):
        async with Client(build_server(gateway, principal, fleet=ceiling)) as client:
            reply = await client.call_tool(
                PREFIX + "deploy", {"revision": review["revision"], "if_state": review["state_id"]}
            )
            assert reply.is_error and reply.structured_content
            assert reply.structured_content["error"] == "grant_changed"
            assert "private_result" not in reply.model_dump_json()
    with Fleet(tmp_path) as site:
        assert site.status()["active"] is None
        assert site.receipt(review["state_id"])["outcome"] == "cancelled"
        assert "private_result" not in str(site.history())


async def test_access_revocation_before_delivery_hides_a_completed_read(tmp_path: Path) -> None:
    gateway = FakeGateway()
    principal = "agent:reader"
    initialize_demo(tmp_path, run=False)
    attachment = Attachment(Surface(tmp_path, "read"))
    grant = gateway.grants[principal]
    async with Client(build_server(gateway, principal, fleet=attachment)) as client:
        with patch.object(gateway, "scopes", side_effect=[grant, frozenset()]):
            result = await client.call_tool(PREFIX + "inventory", {})
        assert result.is_error and result.structured_content
        assert result.structured_content["error"] == "grant_changed"
        assert "devices" not in result.structured_content


def scripted_builder() -> FakeGateway:
    """Stand in for an installed gateway factory in a separate process."""
    gateway = FakeGateway()
    gateway.widen("agent:act", "build")
    return gateway


@pytest.mark.parametrize(
    ("factory", "ceiling", "expected"),
    [
        ("FakeGateway", "operate", READ_ONLY),
        ("scripted_builder", None, READ_ONLY),
        ("scripted_builder", "propose", PROPOSE),
        ("scripted_builder", "operate", frozenset(TOOLS)),
    ],
)
async def test_installed_gateway_command_uses_the_current_grant_and_connection_ceiling(
    tmp_path: Path, factory: str, ceiling: str | None, expected: frozenset[str]
) -> None:
    import sys

    from mcp.client.stdio import StdioServerParameters

    from neuromast.fleet import Fleet
    from neuromast.owner import private

    token = tmp_path / "fixture.token"
    private(token, "token-act\n")
    home = tmp_path / "site"
    review = initialize_demo(home, run=False)
    args = [
        "-m",
        "neuromast.cli",
        "serve",
        "--gateway",
        "test_fleet_attachment:" + factory,
        "--token-file",
        str(token),
        "--fleet-home",
        str(home),
        "--no-channel",
    ]
    if ceiling is not None:
        args.extend(["--fleet-access", ceiling])
    process = StdioServerParameters(command=sys.executable, args=args, cwd=Path(__file__).parent)
    async with Client(process) as client:
        assert await visible(client) == expected
        assert not (await client.call_tool("nm_describe", {})).is_error
        assert (await client.call_tool(PREFIX + "approve", {})).is_error
        args_change = {"revision": review["revision"], "if_state": review["state_id"]}
        result = await client.call_tool(PREFIX + "deploy", args_change)
        assert result.is_error == ("deploy" not in expected)
        status = (await client.call_tool(PREFIX + "status", {})).structured_content
        assert status and status["running"] == ("deploy" in expected)
        if "deploy" in expected:
            assert result.structured_content and result.structured_content["outcome"] == "ok"
            assert status["active"] == review["revision"]
            assert not (await client.call_tool(PREFIX + "stop", {})).is_error
    with Fleet(home) as owner:
        status = owner.status()
        assert not status["running"]
        assert status["health"] == ("stopped" if "deploy" in expected else "idle")
