"""AUTH-2: the authority checks `args` against the installed action's input before costing it.

SP-31: it takes no word from the gateway, so these tests ask the authority directly.
"""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.records import record_digest

from .rig import AGENT, LAMP, Rig, installed, record
from .test_authority import begin, challenge


@pytest.mark.parametrize(
    ("args", "field"),
    [({"for_ms": -100000}, "for_ms"), ({}, "for_ms"), ({"for_ms": 400, "extra": 1}, "args")],
)
def test_the_authority_refuses_args_outside_the_installed_input(
    tmp_path: Path, args: dict[str, Any], field: str
) -> None:
    rig = Rig(tmp_path)
    rig.authority.seen(AGENT)
    request = {"principal": AGENT, "cmd": "neg", "target": LAMP, "args": args}
    refused = rig.authority.begin(request | {"origin": "direct"})["refused"]
    assert refused["field"] == field
    assert refused["enforcer"] == "authority" and refused["retry"] == "never"
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 0


def test_an_out_of_range_duration_is_a_bound_refusal(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    refused = begin(rig, "neg", for_ms=-100000)["refused"]
    assert refused["reason"] == "out_of_range"
    assert (refused["field"], refused["value"], refused["bound"]) == ("for_ms", -100000, 1)


def test_a_negative_request_never_credits_the_grants_daily_total(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    description = installed()
    description["actions"]["lamp"]["nm:site"]["class"] = "damaging"
    rig.service.put_thing(description)
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"][0]["class_max"] = "damaging"
    grant["effects"][0]["max_total"] = {"on_ms_per_day": 1000}
    del grant["effects"][0]["armed"]
    rig.service.put_grant(grant | {"digest": record_digest(grant)})

    def pulse(cmd: str, ms: int) -> bool:
        rig.service.confirm_presence(AGENT, LAMP)
        request = {"principal": AGENT, "cmd": cmd, "target": LAMP, "args": {"for_ms": ms}}
        asked = rig.authority.begin(request | {"origin": "direct"})
        signed = rig.authority.sign(cmd, challenge(rig, asked)) if "challenge" in asked else asked
        rig.advance(2000)
        return "adm" in signed

    assert not pulse("neg", -100000)
    assert sum(pulse(f"p{i}", 500) for i in range(6)) == 2
