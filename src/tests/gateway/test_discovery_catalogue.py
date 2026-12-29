"""Published setup guidance and current calibration IDs are reads, never permissions."""

import json
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp_types import TextResourceContents

from neuromast.gateway.records import errors
from neuromast.mcp.server import build_server
from neuromast.wiring import Local, Opened

from ..support import THING
from .rig import AGENT, READER, SOIL, Rig
from .test_setup import point, probe, setup


def test_recipes_are_explicit_scoped_reads_with_no_site_side_effects(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    head = rig.journal.head()
    first = rig.gateway.describe(READER, {})
    assert not {"recipe", "recipes", "cal"}.intersection(first)
    listing: Any = rig.gateway.describe(READER, {"what": "recipes"})
    assert not errors(listing, "tools/nm_describe.result.json")
    identities = {r["id"] for r in listing["recipes"]}
    assert {"recipe:soil-unplug", "recipe:press-the-stop"} <= identities
    for identity in identities:
        request = {"what": "recipe", "id": identity}
        item: Any = rig.gateway.describe(READER, request)
        assert not errors(item, "tools/nm_describe.result.json")
        assert item["recipe"]["id"] == identity
        assert not item["recipe"]["permitted_effects"]
        assert item["recipe"]["objective_template"]["executable"] is False
        item["recipe"]["title"] = "local reader's unrelated copy"
        again: Any = rig.gateway.describe(READER, request)
        assert again["recipe"]["title"] != item["recipe"]["title"]
    absent: Any = rig.gateway.describe(READER, {"what": "recipe", "id": "recipe:unknown"})
    assert "recipe" not in absent and "what=recipes" in absent["next"]
    assert rig.journal.head() == head and not rig.cable.writes


def test_device_calibrations_match_setup_and_stay_within_visible_refs(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    def calibration() -> dict[str, str]:
        before = rig.journal.head()
        result: Any = rig.gateway.describe(AGENT, {"what": "thing", "id": THING})
        assert result["cal"] == setup(rig, "status", thing=THING)["things"][0]["cal"]
        assert not errors(result, "tools/nm_describe.result.json")
        assert rig.journal.head() == before
        return {c["ref"]: c["cal"] for c in result["cal"]}

    assert calibration()["soil_raw"] == "none"
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    cal = probe(rig, "calibrate_commit")["cal"]
    assert calibration()["soil_raw"] == cal
    prop = rig.link.description["properties"]["soil_raw"]
    prior = prop.get("nm:site", {})
    prop["nm:site"] = prior | {"subject": "another-pot"}
    # The per-device list must not publish calibration IDs for excluded subjects.
    hidden: Any = rig.gateway.describe(AGENT, {"what": "thing", "id": THING})
    assert all(x["ref"] != "soil_raw" for x in hidden["cal"])
    prop["nm:site"] = prior
    assert rig.gateway.state.calibration(SOIL) == cal
    assert probe(rig, "probe_replaced")["voided_cal"] == cal
    assert calibration()["soil_raw"] == "none"


@pytest.mark.anyio
async def test_mcp_discovery_and_recipe_resource_are_the_same_record(tmp_path: Path) -> None:
    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)
        rig.gateway.tick()
        return rig.gateway, rig.close

    local = Local(opener, {})
    try:
        async with Client(build_server(local, READER)) as client:
            listing = await client.call_tool("nm_describe", {"what": "recipes"})
            assert not listing.is_error and listing.structured_content
            choice = next(
                r for r in listing.structured_content["recipes"] if r["id"] == "recipe:soil-unplug"
            )
            identity = choice["id"]
            reply = await client.call_tool("nm_describe", {"what": "recipe", "id": identity})
            assert not reply.is_error and reply.structured_content
            (document,) = (await client.read_resource(f"neuromast://recipe/{identity}")).contents
            assert isinstance(document, TextResourceContents)
            assert json.loads(document.text) == reply.structured_content
            recipe = reply.structured_content["recipe"]
            assert recipe["title"] == choice["title"]
            assert any(pin["pin"] == "GP28" for pin in recipe["pins"])
            assert not recipe["objective_template"]["hardware_verified"]
    finally:
        local.close()
