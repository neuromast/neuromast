"""AUTH-3: SP-21 allows `tunable` ranges only for a benign, self-ending effect."""

import json
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.console import Console
from neuromast.gateway.records import record_digest

from .rig import AGENT, LAMP, Rig, installed, record, rehearse
from .test_authority import challenge, rule_begin
from .test_console import Authenticator


def damaging(rig: Rig) -> dict[str, Any]:
    """Install the lamp as a guarded damaging output, and return a shadowed acting rule."""
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:site"].update({"class": "damaging", "enforcer": "guard:lamp"})
    action["nm:interlocks"] = ["cover"]
    rig.service.put_thing(description)
    rule = record("rule-acting.json")  # carries tunable {"cooldown_ms": 1000..10000}
    rig.service.confirm_rule_shadow(rule, rig.wall.ms - 1000, rig.wall.ms)
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"][0]["class_max"] = "damaging"
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, LAMP)
    return rule


def test_the_console_offers_no_ranges_for_a_damaging_rule(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765, setup_code="code-1")
    owner = Authenticator(console.origin)
    console.register("code-1", owner.create(console.registration_options("code-1")))
    rule = damaging(rig)
    pending = rehearse(rig, rule)
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    assert approval["class"] == "damaging" and "tunable" not in approval


def test_the_console_keeps_ranges_for_a_benign_pulse(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765, setup_code="code-1")
    owner = Authenticator(console.origin)
    console.register("code-1", owner.create(console.registration_options("code-1")))
    rule = record("rule-acting.json")
    pending = rehearse(rig, rule)
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    assert approval["tunable"] == rule["tunable"]


def stored_with_ranges(rig: Rig, rule: dict[str, Any]) -> dict[str, Any]:
    approval: dict[str, Any] = record("approval-rule.json") | {"class": "damaging"}
    approval["tunable"] = rule["tunable"]
    return approval


def test_an_approval_with_ranges_for_a_damaging_target_is_not_kept(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = damaging(rig)
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    with pytest.raises(ValueError, match="SP-21"):
        rig.service.put_approval(stored_with_ranges(rig, rule))


def test_a_retune_of_a_damaging_rule_is_not_signed(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = damaging(rig)
    approval = stored_with_ranges(rig, rule)
    rehearse(rig, rule)
    rig.service.put_approval({k: v for k, v in approval.items() if k != "tunable"})
    # Preserve the rehearsal but model legacy ranges stored before SP-21 enforcement.
    rig.service.db.execute(
        "UPDATE approvals SET body = ? WHERE id = ?", (json.dumps(approval), approval["id"])
    )
    rule["approval"] = approval["id"]
    del rule["tuned"]
    assert "challenge" in rule_begin(rig, rule)
    retuned = rule | {"tuned": {"cooldown_ms": 1000}}
    refused = rule_begin(rig, retuned)["refused"]
    assert refused["field"] == "cooldown_ms" and refused["reason"] == "out_of_range"
    assert refused["bound"] == "not tunable" and refused["enforcer"] == "authority"
    asked = rule_begin(rig, rule)
    assert "adm" in rig.authority.sign("r1", challenge(rig, asked))
