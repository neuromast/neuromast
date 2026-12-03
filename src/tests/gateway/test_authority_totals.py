"""AUTH-1: a total is accepted only under a name whose period the authority enforces.

`on_ms_per_day` for a grant's effect and an approval's day, `on_ms` for one armed window.
Any other name is refused at the console, at install, and before a signature, never
reinterpreted.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.console import Console, Refused
from neuromast.gateway.records import record_digest

from .rig import AGENT, LAMP, Rig, record
from .test_authority import begin, rule_begin
from .test_console import Authenticator


def week_rule() -> dict[str, Any]:
    rule = record("rule-acting.json")
    rule["effect"]["then"]["max_total"] = {"on_ms_per_week": 500}
    rule["digest"] = record_digest(rule)
    return rule


def test_the_console_shows_no_total_it_would_not_enforce_as_named(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765, setup_code="code-1")
    owner = Authenticator(console.origin)
    console.register("code-1", owner.create(console.registration_options("code-1")))
    pending = rig.authority.ask("rule", "act", AGENT, LAMP, week_rule())
    with pytest.raises(Refused, match="on_ms_per_week"):
        console.approval_options(pending)
    assert "on_ms_per_week" not in console.page()


def test_an_approval_with_an_unenforced_period_is_not_kept(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    approval = record("approval-rule.json") | {"max_total": {"on_ms_per_week": 500}}
    with pytest.raises(ValueError, match="on_ms_per_week"):
        rig.service.put_approval(approval)
    assert (
        rig.service.db.execute("SELECT 1 FROM approvals WHERE id = ?", (approval["id"],)).fetchone()
        is None
    )


@pytest.mark.parametrize(
    ("where", "totals"),
    [
        ("effect", {"on_ms_per_week": 500}),
        ("effect", {"on_ms": 500}),
        ("armed", {"on_ms_per_day": 500}),
        ("armed", {"on_ms_per_hour": 500}),
    ],
)
def test_a_grant_with_an_unenforced_period_is_not_installed(
    tmp_path: Path, where: str, totals: dict[str, int]
) -> None:
    rig = Rig(tmp_path)
    grant: dict[str, Any] = record("grant.json")
    effect = grant["effects"][0]
    (effect if where == "effect" else effect["armed"])["max_total"] = totals
    grant["digest"] = record_digest(grant)
    with pytest.raises(ValueError, match="max_total"):
        rig.service.put_grant(grant)
    assert rig.service.revoke("grants", grant["id"]) == "complete"
    grant["revision"] += 1
    with pytest.raises(ValueError, match="max_total"):
        rig.service.set_console_grant(grant)
    kept = rig.service.console_grant(grant["id"])
    assert kept is not None and kept["revision"] == grant["revision"] - 1


def test_a_stored_approval_with_an_unenforced_period_signs_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = week_rule()
    approval = record("approval-rule.json")
    approval |= {"subject_digest": rule["digest"], "max_total": {"on_ms_per_week": 500}}
    rig.service.db.execute(
        "INSERT INTO approvals VALUES (?, ?)", (approval["id"], json.dumps(approval))
    )
    rule["approval"] = approval["id"]
    refused = rule_begin(rig, rule)["refused"]
    assert refused["field"] == "on_ms_per_week" and refused["enforcer"] == "authority"


@pytest.mark.parametrize("where", ["effect", "armed"])
def test_a_stored_grant_with_an_unenforced_period_signs_nothing(tmp_path: Path, where: str) -> None:
    rig = Rig(tmp_path)
    grant: dict[str, Any] = record("grant.json")
    effect = grant["effects"][0]
    (effect if where == "effect" else effect["armed"])["max_total"] = {"on_ms_per_week": 10**9}
    rig.service.db.execute(
        "UPDATE grants SET body = ? WHERE id = ?", (json.dumps(grant), grant["id"])
    )
    window = record("approval-window.json") | {"subject_digest": record_digest(grant)}
    rig.service.db.execute(
        "UPDATE approvals SET body = ? WHERE id = ?", (json.dumps(window), window["id"])
    )
    refused = begin(rig, "w1")["refused"]
    assert refused["field"] == "on_ms_per_week" and refused["enforcer"] == "authority"
