"""Installation rules in the authority service: one output, its site block and the driver index.

Simulated only: nm-sim on clocks the test moves by hand.
"""

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import Launch, launch_plan
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import DAY_MS, iso

from ..support import THING
from .rig import AGENT, FIXTURES, LAMP, Rig, fresh_index, installed, record

LAMP_B = f"{THING}/lamp_b"


def aliased(enforcer: str = "device") -> dict[str, Any]:
    """nm-sim-plant with a second ref, `lamp_b`, naming the lamp's physical output."""
    description = installed()
    alias = copy.deepcopy(description["actions"]["lamp"])
    alias["nm:site"]["enforcer"] = enforcer
    description["actions"]["lamp_b"] = alias
    return description


def other_thing(enforcer: str) -> dict[str, Any]:
    """A second installed thing whose only output names the lamp's physical output."""
    description = installed()
    description["id"] = "urn:nm:thing:0000000000000001"
    lamp = description["actions"]["lamp"]
    lamp["nm:site"]["enforcer"] = enforcer
    description["actions"] = {"lamp": lamp}
    return description


def signed_pulse(rig: Rig, cmd: str, target: str, for_ms: int) -> dict[str, Any]:
    rig.authority.seen(AGENT)
    request = {"principal": AGENT, "cmd": cmd, "target": target, "args": {"for_ms": for_ms}}
    return rig.authority.begin(request | {"origin": "direct"})


def test_two_refs_naming_one_output_must_resolve_to_one_enforcer(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for refused in (aliased("guard:lamp"), aliased("gateway")):
        with pytest.raises(ValueError, match="DC-1"):
            rig.service.put_thing(refused)
    # Two nodes each with their own `device` enforcer are two enforcers for one output.
    with pytest.raises(ValueError, match="DC-1"):
        rig.service.put_thing(other_thing("device"))
    assert rig.service.thing(THING) == installed()
    assert rig.service.thing("urn:nm:thing:0000000000000001") is None
    rig.service.put_thing(aliased("device"))
    assert rig.service.thing(THING) == aliased("device")


def grant_alias(rig: Rig, on_ms_per_day: int = 10000) -> None:
    """Install the aliased lamp and grant `lamp_b` with its own window and daily total."""
    rig.service.put_thing(aliased())
    grant: dict[str, Any] = record("grant.json")
    second = copy.deepcopy(grant["effects"][0])
    second["target"] = LAMP_B
    second["max_total"] = {"on_ms_per_day": on_ms_per_day}
    second["armed"]["approval"] = "approval:lamp-b-window-1"
    grant["effects"].append(second)
    grant["digest"] = record_digest(grant)
    rig.service.put_grant(grant)
    window = record("approval-window.json") | {"subject_digest": grant["digest"]}
    rig.service.put_approval(window)
    rig.service.put_approval(window | {"id": second["armed"]["approval"], "target": LAMP_B})


def test_aliases_of_one_output_are_one_budget_in_the_authority(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_alias(rig, on_ms_per_day=500)
    asked = signed_pulse(rig, "c1", LAMP, 400)
    reply = rig.drivers.call(THING, "challenge", asked["challenge"])
    assert isinstance(reply, Result)
    assert "adm" in rig.authority.sign("c1", dict(reply.result))
    # 400 ms already spent on the lamp counts against the alias's 500 ms a day.
    refused = signed_pulse(rig, "c2", LAMP_B, 200)["refused"]
    assert (refused["reason"], refused["field"], refused["value"]) == (
        "over_budget",
        "on_ms_per_day",
        600,
    )
    assert "challenge" in signed_pulse(rig, "c3", LAMP_B, 100)


def test_describe_counts_authority_starts_against_every_alias(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_alias(rig)
    assert rig.pulse("c1", 100)["state"] == "running"

    # A signed admission also costs a start while the authority lacks proof it was unused.
    pending = signed_pulse(rig, "c2", LAMP, 100)
    reply = rig.drivers.call(THING, "challenge", pending["challenge"])
    assert isinstance(reply, Result)
    assert "adm" in rig.authority.sign("c2", dict(reply.result))

    card = rig.gateway.describe(AGENT, {"what": "thing", "id": THING})
    left: Any = card["left"]
    assert {effect["target"]: effect["starts_left"] for effect in left["effects"]} == {
        LAMP: 38,
        LAMP_B: 38,
    }


def test_a_changed_load_voids_its_site_block_until_the_owner_reapproves(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_alias(rig)
    assert "challenge" in signed_pulse(rig, "c1", LAMP, 100)
    rig.service.change_load(LAMP)
    # The node and the maker's manifest are unchanged; only the load on the output moved.
    described = rig.drivers.call(THING, "describe", {})
    assert isinstance(described, Result)
    assert described.result["manifest"] == installed()["nm:site"]["manifest"]
    for cmd, target in (("c2", LAMP), ("c3", LAMP_B)):
        refused = signed_pulse(rig, cmd, target, 100)["refused"]
        assert (refused["reason"], refused["field"]) == ("denied", "nm:site")
    with pytest.raises(ValueError, match="outside the approval matrix"):
        rig.service.put_approval(record("approval-rule.json"))
    with pytest.raises(ValueError, match="installed output"):
        rig.service.change_load(f"{THING}/no_such_output")
    rig.service.put_thing(aliased())
    rig.service.put_approval(record("approval-rule.json"))
    assert "challenge" in signed_pulse(rig, "c4", LAMP, 100)
    assert "challenge" in signed_pulse(rig, "c5", LAMP_B, 100)


def spectro(version: str = "0.1.0") -> tuple[Launch, dict[str, Any]]:
    """The simulated spectrometer's write-capable launch plan and installed description."""
    driver: dict[str, Any] = json.loads((FIXTURES / "nm-sim-spectro.driver.json").read_text())
    driver["entry"] = [sys.executable, "-m", "neuromast.adapters.nm_sim_spectro"]
    driver["version"] = version
    description: dict[str, Any] = json.loads(
        (FIXTURES / "nm-sim-spectro.installed.json").read_text()
    )
    ops = {"acquire": ["start", "cancel"]}
    plan = launch_plan(driver, description["id"], {"port": "simulated"}, {}, ops, True, None)
    return plan, description


def test_a_write_capable_driver_needs_a_fresh_index_or_an_owner_override(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    plan, description = spectro()
    rig.service.put_thing(description)

    def enable(service: Service, plan: Launch, index: dict[str, Any] | None) -> None:
        service.start_adapter(plan, tmp_path, gateway_uid=os.getuid(), simulated=True, index=index)

    now = rig.wall.ms
    stale = fresh_index(plan, expires=iso(now - 1))
    listed: dict[str, str] = {}
    unlisted = fresh_index(plan, expires=iso(now + DAY_MS)) | {"drivers": listed}
    withdrawn = fresh_index(plan, expires=iso(now + DAY_MS)) | {
        "drivers": {plan.driver: "withdrawn"}
    }
    indexes: list[dict[str, Any] | None] = [None, stale, unlisted, withdrawn]
    for index in indexes:
        with pytest.raises(PermissionError, match="DC-21"):
            enable(rig.service, plan, index)
    rig.service.override_stale_index("sha256:" + "0" * 64)
    with pytest.raises(PermissionError, match="DC-21"):
        enable(rig.service, plan, stale)
    rig.service.override_stale_index(plan.driver)
    enable(rig.service, plan, stale)
    read = rig.authority.adapter(description["id"]).call("read", {"refs": ["run_state"]})
    assert isinstance(read, Result)


def test_an_enabled_driver_keeps_reading_on_a_stale_index_but_a_new_one_waits(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    plan, description = spectro()
    rig.service.put_thing(description)
    rig.service.start_adapter(
        plan, tmp_path, gateway_uid=os.getuid(), simulated=True, index=fresh_index(plan)
    )
    rig.service.close()
    # The authority restarts after the index went stale: the same driver starts and reads.
    service = Service(tmp_path / "authority.db", rig.wall, monotonic=rig.wall)
    try:
        stale = fresh_index(plan, expires=iso(rig.wall.ms - 1))
        updated, _ = spectro("0.1.1")
        with pytest.raises(PermissionError, match="DC-21"):
            service.start_adapter(
                updated, tmp_path, gateway_uid=os.getuid(), simulated=True, index=stale
            )
        service.start_adapter(plan, tmp_path, gateway_uid=os.getuid(), simulated=True, index=stale)
        session = AuthorityClient(InProcess(service), gateway_uid=os.getuid() + 1).adapter(
            description["id"]
        )
        assert isinstance(session.call("read", {"refs": ["run_state"]}), Result)
    finally:
        service.close()
