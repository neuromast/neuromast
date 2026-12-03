"""A device number canonical JSON cannot write becomes an unknown fact, and the tick goes on."""

from pathlib import Path
from typing import Any, cast

import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors

from ..support import THING
from .rig import SOIL, Rig

BUTTON = f"{THING}/button"


@pytest.mark.parametrize(
    "odd", [float("inf"), float("-inf"), 10**400], ids=["1e400", "-1e999", "10**400"]
)
def test_an_unwritable_reading_is_unknown_by_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, odd: float
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    call = rig.drivers.call

    def odd_soil(thing: str, method: str, params: Any) -> Any:
        # What `decode` would hand over for 1e400, -1e999 or a 400-digit integer.
        reply = call(thing, method, params)
        if method == "read" and isinstance(reply, Result):
            for item in cast(list[dict[str, Any]], reply.result["pack"]):
                if item["n"] == "soil_raw":
                    item["v"] = odd
        return reply

    monkeypatch.setattr(rig.drivers, "call", odd_soil)
    rig.advance(60_000)
    rig.gateway.tick()
    soil = rig.gateway.state.latest(SOIL)
    button = rig.gateway.state.latest(BUTTON)
    assert soil is not None and button is not None
    assert (soil["state"], soil["value"], soil.get("why")) == ("unknown", None, "fault")
    assert soil.get("last_valid", {}).get("value") == 24718
    assert errors(soil, "fact.schema.json") == []
    assert button["state"] == "fresh" and button.get("inputs") == [f"{BUTTON}#b1.2"]
    rig.advance(60_000)
    rig.gateway.tick()
    again = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.advance(60_000)
    again.tick()
    assert again.state.latest(SOIL) is not None
