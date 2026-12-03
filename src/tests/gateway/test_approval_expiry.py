"""A console approval's expiry is a time, not text (GC-8). Simulated only."""

from pathlib import Path
from typing import Any

import pytest

from .rig import AGENT, Rig, record, regrant
from .test_objectives import propose


@pytest.mark.parametrize(
    ("expires", "live"),
    [
        ("2026-11-22T21:00:00+05:00", False),  # 16:00Z, three hours before the rig's clock
        ("2026-11-22T19:00:00+00:00", False),
        ("2026-11-22T18:00:00-02:00", True),  # 20:00Z
    ],
)
def test_a_watch_approval_with_an_offset_is_live_only_until_its_time(
    tmp_path: Path, expires: str, live: bool
) -> None:
    rig = Rig(tmp_path)
    rig.service.put_grant(regrant(record("grant.json"), min_hold_ms=0, min_cooldown_ms=0))
    computed = record("rule-notify.json")["inputs"][0] | {"kind": "computed"}
    digest = propose(rig, inputs=[computed])["rules"][0]["digest"]
    rig.gateway.objective(AGENT, {"action": "test", "id": "rule:basil-dry"})
    arm = {"action": "arm", "id": "rule:basil-dry", "digest": digest}
    asked: Any = rig.gateway.objective(AGENT, arm)
    assert asked["refused"]["field"] == "approval"
    (waiting,) = rig.service.pending()
    approval: dict[str, Any] = {
        k: waiting[k] for k in ("kind", "subject_digest", "target", "scope", "principal")
    } | {
        "subject": "rule:basil-dry",
        "worst_case": "a note",
        "producers": [],
        "evidence": "summary",
        "id": "approval:w1",
        "given": {"at": "2026-11-22T15:00:00Z", "method": "webauthn"},
        "expires": expires,
        "journal_rev": 1,
    }
    rig.service.put_approval(approval)
    armed: Any = rig.gateway.objective(AGENT, arm)
    assert ("refused" not in armed) is live, armed
