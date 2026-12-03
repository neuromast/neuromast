"""The onboarding diagnostics are structured MCP replies and agree with their schemas."""

import json
from typing import Any

import pytest
from fake_gateway import FakeGateway, record
from mcp import Client

from neuromast.gateway.inventory import LINK_LOST, absent
from neuromast.mcp.server import build_server

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("camera_state", ["absent", "busy", "permission_denied", "no_frame"])
async def test_camera_inventory_goes_over_mcp_with_a_cause_and_next_action(
    camera_state: str,
) -> None:
    card = record("describe-card")
    card["cameras"] = (
        {
            **absent(),
            "nodes": [],
        }
        if camera_state == "absent"
        else {
            "state": "present",
            "nodes": [
                {
                    "id": card["things"][0]["id"],
                    "title": "Scripted camera",
                    "simulated": True,
                    "route": "nm+stdio://scripted/",
                    "captures": [
                        {
                            "ref": "frame",
                            "state": camera_state,
                            "reason": "no_response",
                            "cause": "Scripted capture fault.",
                            "next": "Check the selected route.",
                        }
                    ],
                }
            ],
        }
    )

    class Inventory(FakeGateway):
        async def describe(self, principal: str, args: Any) -> Any:
            return card

    async with Client(build_server(Inventory(), "agent:reader")) as client:
        listed = (await client.list_tools()).tools
        reply = await client.call_tool("nm_describe", {})
    assert not reply.is_error and reply.structured_content == card
    assert listed[0].output_schema is not None
    assert "cameras" in listed[0].output_schema["properties"]


async def test_mcp_returns_link_loss_with_last_fresh_age_and_preserves_null_current() -> None:
    photo: dict[str, Any] = {
        "subject": "scripted-tray",
        "fact": "tray_frame",
        "value": None,
        "kind": "inferred",
        "state": "unknown",
        "observed": "2026-11-27T00:00:02Z",
        "produced": "2026-11-27T00:00:02Z",
        "producer": "urn:nm:thing:0123456789abcdef/tray_frame",
        "why": "no_response",
        "detail": LINK_LOST,
        "journal_rev": 2,
        "simulated": True,
        "last_valid": {
            "value": {"digest": "sha256:" + "a" * 64},
            "observed": "2026-11-27T00:00:01Z",
            "age_ms": 1000,
        },
    }

    class LinkLost(FakeGateway):
        async def observe(self, principal: str, args: Any) -> Any:
            return {"mode": "snapshot", "journal_rev": 2, "cursor": "j2", "facts": [photo]}

    async with Client(build_server(LinkLost(), "agent:reader")) as client:
        reply = await client.call_tool("nm_observe", {"mode": "snapshot"})
    assert not reply.is_error and reply.structured_content is not None
    assert reply.structured_content["facts"] == [photo]
    assert json.loads(getattr(reply.content[0], "text", ""))["facts"] == [photo]
