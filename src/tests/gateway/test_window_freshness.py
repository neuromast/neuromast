"""A window@1 fact carries its source's freshness, so it goes stale with it. Simulated."""

from pathlib import Path
from typing import Any, cast

import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.records import errors

from .rig import AGENT, Rig, record


def test_a_window_goes_stale_when_its_source_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    proposal = record("objective-propose-call.json")["objective"] | {
        "rules": [],
        "maintain": [
            {"fact": "trend", "builder": "window@1", "params": {"of": "soil_raw", "span_s": 86400}}
        ],
    }
    made: Any = rig.gateway.objective(AGENT, {"action": "propose", "objective": proposal})
    rig.gateway.objective(
        AGENT, {"action": "arm", "id": "obj:basil", "digest": made["objective"]["digest"]}
    )
    for step in range(5):
        rig.port.plant.soil = 26_000 + 50 * step
        rig.advance(60_000)
        rig.gateway.tick()
    trend = rig.gateway.state.latest("basil/trend")
    soil = rig.gateway.state.latest("basil/soil_raw")
    assert trend is not None and soil is not None and trend["state"] == "fresh"
    assert trend.get("valid_until") == soil.get("valid_until")
    assert errors(trend, "fact.schema.json") == []
    call = rig.drivers.call

    def silent_soil(thing: str, method: str, params: Any) -> Any:
        reply = call(thing, method, params)
        if method == "read" and isinstance(reply, Result):
            result = cast(dict[str, Any], reply.result)
            result["pack"] = [item for item in result["pack"] if item["n"] != "soil_raw"]
        return reply

    monkeypatch.setattr(rig.drivers, "call", silent_soil)
    for _ in range(10):
        rig.advance(60_000)
        rig.gateway.tick()
    snapshot: Any = rig.gateway.observe(AGENT, {"mode": "snapshot"})
    states = {fact["fact"]: fact["state"] for fact in snapshot["facts"]}
    assert states["soil_raw"] == "stale"
    assert states["trend"] == "stale"
