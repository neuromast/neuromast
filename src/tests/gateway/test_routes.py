"""Registers routes locally, redacts credentials and shares host quota across routes."""

from pathlib import Path
from typing import cast

import pytest

from neuromast.gateway.records import Grant, Rule, errors

from .rig import AGENT, Rig, record


def test_routes_share_quota_and_the_agent_reads_only_public_route_fields(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    route = record("describe-routes.json")["routes"][0]
    private = route | {"credential": "local-keychain:host-token"}
    rig.service.register_route(private)
    other = "route:other"
    rig.service.register_route(private | {"id": other})
    with pytest.raises(ValueError, match="keeps its quota account"):
        rig.service.register_route(private | {"quota_account": "reset-budget"})
    assert "error" in rig.service.handle({"op": "register_route", "route": private})
    result = rig.gateway.describe(AGENT, {"what": "routes"})
    assert not errors(result, "tools/nm_describe.result.json")
    assert result["routes"] == [route]
    original = record("grant.json")
    grant = cast(
        Grant,
        original
        | {
            "attention": original["attention"]
            | {
                "wakes_per_hour": 1,
                "routes": [route["id"], other],
            }
        },
    )
    rule = record("rule-notify.json")
    first = rig.gateway.attention.occurrence(cast(Rule, rule), grant, "fire", "basil", [])
    assert first is not None and first["kind"] == "wake"
    rule["effect"]["tell"]["route"] = other
    assert rig.gateway.attention.occurrence(cast(Rule, rule), grant, "fire", "basil", []) is None
    assert rig.gateway.attention.wakes_today(other) == 1
