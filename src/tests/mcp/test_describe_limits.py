"""`nm_describe what=thing` lists each output's limits before a request is sent. Simulated only."""

import json
from importlib.resources import files
from typing import Any

import pytest
from fake_gateway import THING, FakeGateway
from mcp import Client
from mcp_types import TextContent

from neuromast.mcp.results import limits, tool_result
from neuromast.mcp.server import build_server

pytestmark = pytest.mark.anyio

SIM = files("neuromast.sim")


def sim(name: str) -> dict[str, Any]:
    return json.loads(SIM.joinpath(name).read_text())


def card(starts: list[dict[str, Any]] | None) -> dict[str, Any]:
    """A `what=thing` card over the simulator's installed description."""
    made: dict[str, Any] = {"site": "bench", "journal_rev": 3}
    made["thing"] = sim("nm-sim-plant.installed.json")
    made["thing_state"] = {"health": "ok", "boot": "b2", "rev": 1, "latched": [], "inhibited": []}
    if starts is not None:
        made["left"] = {"wakes_today": 0, "effects": starts}
    return made


def test_each_output_lists_its_argument_bounds_device_limits_and_starts_left() -> None:
    lamp = f"{THING}/lamp"
    said = limits(card([{"target": lamp, "starts_left": 40}]))
    assert said is not None
    assert "lamp: for_ms 1 to 500 ms; max_on_ms 500, on_ms_per_min 1000" in said
    assert "40 starts left today." in said
    assert "oled: msg one of ok, water_me, probe_out; for_ms 1 to 10000 ms" in said
    assert "glow: on true or false" in said and "dimmer: level_pct 0 to 80 %" in said
    assert "glow: on true or false; max_hold_ms 3000" in said
    assert said.count("not in your grant") == 3


def test_each_action_names_its_installed_enforcer_and_grant_count() -> None:
    described = card([{"target": f"{THING}/lamp", "starts_left": 39}])
    described["thing"]["actions"]["lamp"]["nm:site"]["enforcer"] = "gateway"
    described["thing"]["actions"]["oled"]["nm:site"]["enforcer"] = "adapter"

    said = limits(described)
    assert said is not None
    lamp, oled = said.partition("lamp: ")[2].split("oled: ", 1)
    assert "Enforced by gateway. Your grant has 39 starts left today." in lamp
    assert "Enforced by adapter." in oled
    assert "Enforced by device." in said


@pytest.mark.parametrize(
    ("scopes", "message"),
    [
        (["observe"], "does not allow nm_request"),
        (["observe", "stop"], "Only action stop is allowed on nm_request"),
    ],
)
def test_a_configured_budget_cannot_offer_starts_without_act(
    scopes: list[str], message: str
) -> None:
    described = card([{"target": f"{THING}/lamp", "starts_left": 39}])
    said = limits(described | {"scopes": scopes})
    assert said and message in said
    assert "starts left" not in said and "for_ms 1 to 500 ms" in said


def test_the_limits_ride_as_a_text_block_after_the_same_json() -> None:
    result = tool_result(card([]))
    blocks = [b.text for b in result.content if isinstance(b, TextContent)]
    assert json.loads(blocks[0])["thing"]["id"] == THING
    assert blocks[1].startswith("Limits from the installed description")
    assert result.is_error is False


def test_a_card_without_a_thing_gets_no_limits_block() -> None:
    assert limits({"site": "bench", "journal_rev": 1}) is None
    assert len(tool_result({"site": "bench", "journal_rev": 1}).content) == 1


async def test_an_agent_reads_the_lamp_bound_from_nm_describe_over_mcp() -> None:
    async with Client(build_server(FakeGateway(), "agent:act")) as client:
        result = await client.call_tool("nm_describe", {"what": "thing", "id": THING})
    blocks = [b.text for b in result.content if isinstance(b, TextContent)]
    assert any("lamp: for_ms 1 to 500 ms" in text for text in blocks[1:])
