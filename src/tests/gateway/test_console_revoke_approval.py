"""AUTH-4: the owner revokes an approval at the console, as a grant is revoked (SP §7.5)."""

from pathlib import Path

import pytest

from neuromast.gateway.console import Refused

from .rig import AGENT, LAMP, record
from .test_authority import challenge, rule_begin
from .test_console import _owner_action, ready  # pyright: ignore[reportPrivateUsage]


def test_the_owner_revokes_a_rule_approval_with_a_gesture(tmp_path: Path) -> None:
    rig, console, owner, pending = ready(tmp_path)
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    rule = record("rule-acting.json") | {"approval": approval["id"]}
    assert "adm" in rig.authority.sign("r1", challenge(rig, rule_begin(rig, rule)))
    assert approval["id"] in console.page() and "Revoke approval" in console.page()
    action = {"operation": "revoke_approval", "id": approval["id"]}
    prepared = console.owner_options(action)
    with pytest.raises(Refused, match="changed"):
        console.owner_action(
            prepared["purpose"], {**action, "id": "approval:other"}, owner.get(prepared["options"])
        )
    assert _owner_action(console, owner, **action)["state"] == "pending"
    rig.advance(5000)
    request = {"principal": AGENT, "cmd": "r2", "target": LAMP, "args": {"for_ms": 250}}
    refused = rig.authority.begin(request | {"origin": "rule", "rule": rule})["refused"]
    assert refused["field"] == "approval" and refused["enforcer"] == "authority"
    assert rig.service.revocations()[0]["id"] == approval["id"]


def test_an_unknown_approval_is_refused(tmp_path: Path) -> None:
    _, console, owner, _ = ready(tmp_path)
    with pytest.raises(Refused, match="unknown approval"):
        _owner_action(console, owner, operation="revoke_approval", id="approval:none")


def test_agent_written_approval_text_is_escaped_on_the_page(tmp_path: Path) -> None:
    rig, console, owner, _ = ready(tmp_path)
    rule = record("rule-acting.json") | {"id": "rule:<b>x</b>"}
    pending = rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    console.approve(pending, owner.get(console.approval_options(pending)))
    assert "rule:&lt;b&gt;x&lt;/b&gt;" in console.page() and "<b>x</b>" not in console.page()
