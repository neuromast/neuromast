"""The authority service checks every admission from its own records (SP-31) and holds the keys."""

import ast
import os
import pwd
import socket
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from neuromast.contract import keys
from neuromast.contract.canonical import digest
from neuromast.contract.messages import Error, Result
from neuromast.gateway import authority
from neuromast.gateway.admission import AuthorityClient, ChildProcess, UnixSocket
from neuromast.gateway.authority import Service
from neuromast.gateway.console import Console
from neuromast.gateway.driver_host import Launch, StdioPort, StdioSession
from neuromast.gateway.local_socket import require_peer
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import DAY_MS
from neuromast.sim.plant import FW, MANIFEST
from neuromast.sim.port import Clock, Memory, SimPort

from ..support import LINK, THING
from .rig import AGENT, LAMP, Rig, Wall, installed, record, rehearse

GATEWAY = Path(__file__).resolve().parents[2] / "neuromast" / "gateway"


def begin(rig: Rig, cmd: str, for_ms: int = 400, **extra: Any) -> dict[str, Any]:
    rig.authority.seen(AGENT)
    request = {"principal": AGENT, "cmd": cmd, "target": LAMP, "args": {"for_ms": for_ms}}
    return rig.authority.begin(request | {"origin": "direct"} | extra)


def challenge(rig: Rig, asked: dict[str, Any]) -> dict[str, Any]:
    reply = rig.drivers.call(THING, "challenge", asked["challenge"])
    assert isinstance(reply, Result)
    return dict(reply.result)


def test_window_checks_follow_the_authority_call_freshness_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    rig.authority.seen(AGENT)
    rig.advance(1000)
    monkeypatch.setattr(authority, "CALL_FRESH_MS", 1)
    result = rig.authority.begin(
        {
            "principal": AGENT,
            "cmd": "stale",
            "target": LAMP,
            "args": {"for_ms": 100},
            "origin": "direct",
        }
    )
    assert result["refused"]["field"] == "liveness"


def test_window_checks_follow_the_authority_window_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)

    def future_window(armed: Mapping[str, Any], now: int) -> tuple[str, int, int]:
        return "future", now + 1, now + 1000

    monkeypatch.setattr(authority, "_window", future_window)
    assert begin(rig, "too-early")["refused"]["field"] == "armed.from"


def test_an_admission_signed_after_its_checks_lets_the_write_through(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    signed = rig.authority.sign("c1", challenge(rig, begin(rig, "c1")))
    write = {"ref": "lamp", "args": {"for_ms": 400}, "cmd": "c1", "rev": signed["rev"]}
    reply = rig.drivers.call(THING, "write", write | {"adm": signed["adm"], "auth": signed["auth"]})
    assert isinstance(reply, Result) and reply.result["state"] == "running"


def test_a_forged_request_under_a_valid_link_tag_is_refused_by_the_node(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    signed = rig.authority.sign("c1", challenge(rig, begin(rig, "c1", 100)))
    forged = {"ref": "lamp", "args": {"for_ms": 500}, "cmd": "c1", "rev": signed["rev"]}
    reply = rig.drivers.call(
        THING, "write", forged | {"adm": signed["adm"], "auth": signed["auth"]}
    )
    assert isinstance(reply, Error) and reply.refusal is not None
    assert reply.refusal.reason == "auth_failed"


def test_an_exchange_slower_than_a_second_is_not_signed(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    asked = begin(rig, "c1")
    result = challenge(rig, asked)
    rig.wall.ms += 1001
    assert rig.authority.sign("c1", result)["refused"]["field"] == "adm.end"


def test_a_wall_clock_step_cannot_hide_a_slow_exchange(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    elapsed = Wall(10)
    rig.service.monotonic = elapsed
    result = challenge(rig, begin(rig, "c1"))
    elapsed.ms += 1001
    rig.wall.ms -= 500
    assert rig.authority.sign("c1", result)["refused"]["field"] == "adm.end"


def test_a_wall_clock_step_cannot_extend_supervision(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, _, request = interlocked(rig)
    elapsed = Wall(10)
    rig.service.monotonic = elapsed
    rig.service.confirm_presence(AGENT, request["target"])
    elapsed.ms += installed()["actions"]["dimmer"]["nm:site"]["on_loss"]["within_ms"]
    assert rig.authority.begin(request)["refused"]["field"] == "liveness"


def test_a_proof_altered_by_the_driver_host_is_not_signed(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = challenge(rig, begin(rig, "c1")) | {"end": 999_999}
    assert rig.authority.sign("c1", result)["refused"]["reason"] == "auth_failed"


@pytest.mark.parametrize("late", [False, True])
def test_the_adapter_send_checks_the_caller_deadline_after_signing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    rig = Rig(tmp_path)
    description = installed()
    description["nm:site"]["binding"] = "stdio/nm05"
    rig.service.put_thing(description)
    elapsed = Wall(100)
    rig.service.monotonic = elapsed
    rig.authority.seen(AGENT)
    session = StdioSession(rig.port)
    adapter_call = Mock(
        side_effect=[
            Result(1, {"boot": "b7", "rev": 1, "nonce": "0" * 16, "now": 1, "end": 601}),
            Result(2, {"state": "running"}),
        ],
    )
    monkeypatch.setattr(session, "call", adapter_call)
    adapters = {THING: (session, Mock(spec=StdioPort), True)}
    monkeypatch.setattr(rig.service, "_adapters", adapters)
    deadline = elapsed.ms + 100
    sign = rig.service._sign  # pyright: ignore[reportPrivateUsage]

    def sign_then_wait(cmd: str, result: Mapping[str, Any], *, adapter: bool) -> dict[str, Any]:
        signed = sign(cmd, result, adapter=adapter)
        assert "adm" in signed
        elapsed.ms += 100 if late else 99
        return signed

    monkeypatch.setattr(rig.service, "_sign", sign_then_wait)
    result = rig.authority.adapter_execute(
        {
            "principal": AGENT,
            "cmd": "c1",
            "target": LAMP,
            "args": {"for_ms": 400},
            "origin": "direct",
            "deadline_ms": deadline,
        }
    )
    methods = [call.args[0] for call in adapter_call.call_args_list]
    if late:
        assert methods == ["challenge"]
        assert result["refused"]["field"] == "expires_ms"
        assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 0
        assert rig.service.revoke("grants", "grant:claude-code-1") == "complete"
    else:
        assert methods == ["challenge", "write"]
        assert "signed" in result


def test_a_refusal_with_the_nodes_proof_refunds_after_the_authority_deadline(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    signed = rig.authority.sign("c1", challenge(rig, begin(rig, "c1")))
    rig.node_clock.ms += 700  # past the admission's end on the node's clock
    write = {"ref": "lamp", "args": {"for_ms": 400}, "cmd": "c1", "rev": signed["rev"]}
    reply = rig.drivers.call(THING, "write", write | {"adm": signed["adm"], "auth": signed["auth"]})
    assert isinstance(reply, Error) and reply.refusal is not None
    assert rig.authority.settle("c1", dict(reply.refusal.data))
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1
    rig.advance(1000)
    begin(rig, "c2")
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 0


def interlocked(rig: Rig, total_ms: int = 2000) -> tuple[str, str, dict[str, Any]]:
    ref = "dimmer"
    target = f"{THING}/{ref}"
    action = installed()["actions"][ref]
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"].append(
        {
            "target": target,
            "budget_key": action["nm:site"]["budget_key"],
            "class_max": "benign",
            "holds": True,
            "max_starts_per_day": 1,
            "max_total": {"on_ms_per_day": total_ms},
        }
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, target)
    return (
        ref,
        target,
        {
            "principal": AGENT,
            "target": target,
            "cmd": "d1",
            "origin": "direct",
            "args": {"level_pct": 20},
        },
    )


def test_a_live_refusal_reserves_the_budget_until_the_same_command_is_readmitted(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    ref, _, request = interlocked(rig)
    signed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    write = {"ref": ref, "args": request["args"], "cmd": "d1", "rev": signed["rev"]}
    old_write = write | {"adm": signed["adm"], "auth": signed["auth"]}
    rig.port.plant.cover = "open"
    reply = rig.drivers.call(THING, "write", old_write)
    assert isinstance(reply, Error) and reply.refusal is not None
    assert reply.refusal.reason == "interlock"
    assert rig.authority.settle("d1", reply.refusal.data)
    rig.port.plant.cover = "closed"
    assert rig.authority.begin(request | {"cmd": "d2"})["refused"]["reason"] == "over_budget"
    assert rig.authority.begin(request | {"args": {"level_pct": 30}})["refused"]["reason"] == (
        "command_conflict"
    )
    replacement = challenge(rig, rig.authority.begin(request))
    assert "refused" in rig.authority.sign("d1", replacement | {"proof": "0" * 32})
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1
    fresh = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1
    stale = rig.drivers.call(THING, "write", old_write)
    assert isinstance(stale, Error)
    accepted = rig.drivers.call(
        THING, "write", write | {"adm": fresh["adm"], "auth": fresh["auth"]}
    )
    assert isinstance(accepted, Result)


def test_a_refused_admission_from_an_earlier_boot_keeps_its_spend_on_a_new_boot(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    ref, _, request = interlocked(rig)
    signed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    write = {"ref": ref, "args": request["args"], "cmd": "d1"}
    write.update({k: signed[k] for k in ("rev", "adm", "auth")})
    rig.port.plant.cover = "open"
    reply = rig.drivers.call(THING, "write", write)
    assert isinstance(reply, Error) and reply.refusal is not None
    assert rig.authority.settle("d1", reply.refusal.data)
    rig.port.plant.cover = "closed"
    rig.port.reboot()
    rig.node_clock.ms += 61000  # past the new boot's lost-budget wait, inside the authority's
    rig.session.hello()
    replacement = challenge(rig, rig.authority.begin(request))
    assert replacement["boot"] != reply.refusal.data["boot"]
    assert rig.authority.sign("d1", replacement)["refused"]["reason"] == "stale_revision"
    assert rig.service.db.execute("SELECT COUNT(*), SUM(on_ms) FROM tally").fetchone() == (1, 2000)
    assert rig.authority.begin(request | {"cmd": "d2"})["refused"]["reason"] == "over_budget"


def test_a_refusal_stripped_of_its_proof_keeps_the_tally(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.authority.sign("c1", challenge(rig, begin(rig, "c1")))
    stripped = {"reason": "expired", "enforcer": "device", "retry": "new_admission"}
    assert not rig.authority.settle("c1", stripped)
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1


def test_a_higher_revision_cannot_transfer_a_refused_admission(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    ref, _, request = interlocked(rig)
    signed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    write = {"ref": ref, "args": request["args"], "cmd": "d1"}
    write.update({k: signed[k] for k in ("rev", "adm", "auth")})
    rig.port.plant.cover = "open"
    reply = rig.drivers.call(THING, "write", write)
    assert isinstance(reply, Error) and reply.refusal is not None
    assert rig.authority.settle("d1", reply.refusal.data)
    rig.port.plant.cover = "closed"
    assert isinstance(rig.drivers.call(THING, "write", write), Result)
    replacement = challenge(rig, rig.authority.begin(request))
    assert rig.authority.sign("d1", replacement)["refused"]["reason"] == "stale_revision"
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1
    rig.advance(4000)
    rig.service.confirm_presence(AGENT, request["target"])
    assert rig.authority.begin(request | {"cmd": "d2"})["refused"]["reason"] == "over_budget"
    assert rig.authority.begin(request)["refused"]["reason"] == "command_conflict"
    assert rig.service.db.execute("SELECT SUM(on_ms) FROM tally").fetchone()[0] == 2000
    rig.advance(DAY_MS)
    rig.service.confirm_presence(AGENT, request["target"])
    assert "challenge" in rig.authority.begin(request | {"cmd": "d2"})


def test_a_revoked_grant_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.service.revoke("grants", "grant:claude-code-1")
    assert begin(rig, "c1")["refused"]["field"] == "grant"


def test_revocation_stays_pending_until_an_outstanding_lease_is_dead(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    ref, _, request = interlocked(rig)
    signed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    grant = "grant:claude-code-1"
    assert rig.service.revoke("grants", grant) == "pending"
    assert rig.authority.begin(request | {"cmd": "d2"})["refused"]["field"] == "grant"
    applied = rig.drivers.call(
        THING,
        "write",
        {
            "ref": ref,
            "args": request["args"],
            "cmd": "d1",
            **{k: signed[k] for k in ("rev", "adm", "auth")},
        },
    )
    assert isinstance(applied, Result) and applied.result["state"] == "running"
    assert rig.service.revocations() == [{"id": grant, "state": "pending"}]
    length = signed["adm"]["end"] - rig.node_clock.ms
    deadline = (length * 101 + 99) // 100
    rig.advance(deadline)
    assert rig.service.revocations() == [{"id": grant, "state": "pending"}]
    rig.advance(1)
    assert rig.service.revocations() == [{"id": grant, "state": "complete"}]


@pytest.mark.parametrize("lose_reply", [False, True])
def test_a_same_revision_challenge_cannot_end_a_renewed_lease(
    tmp_path: Path, lose_reply: bool
) -> None:
    rig = Rig(tmp_path)
    ref, target, request = interlocked(rig, total_ms=3000)
    description = installed()
    site = description["actions"][ref]["nm:site"]
    site["on_loss"]["within_ms"] = 2050
    settling = 25
    description["actions"][ref]["nm:limits"]["settle_ms"] = settling
    rig.service.put_thing(description)

    signed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    applied = rig.drivers.call(
        THING,
        "write",
        {"ref": ref, "cmd": "d1", "args": request["args"]}
        | {k: signed[k] for k in ("rev", "adm", "auth")},
    )
    assert isinstance(applied, Result)
    renew_at = 400
    rig.advance(renew_at)
    rig.service.confirm_presence(AGENT, target)
    renewal = request | {"renew": True}
    renewed = rig.authority.sign("d1", challenge(rig, rig.authority.begin(renewal)))
    if lose_reply:
        rig.cable.lose.add("renew")
    response = rig.drivers.call(
        THING, "renew", {"ref": ref, "cmd": "d1"} | {k: renewed[k] for k in ("rev", "adm", "auth")}
    )
    assert response is None if lose_reply else isinstance(response, Result)
    assert rig.port.node.holds[ref]["end"] == renewed["adm"]["end"]

    newer = challenge(rig, rig.authority.begin(renewal))
    assert newer["rev"] == renewed["rev"]
    grant = "grant:claude-code-1"
    assert rig.service.revoke("grants", grant) == "pending"
    assert rig.authority.sign("d1", newer)["refused"]["field"] == "grant"

    converted_window = (2000 * 101 + 99) // 100
    rig.advance(converted_window + settling + 1 - renew_at)
    assert rig.node_clock.ms < renewed["adm"]["end"]
    assert rig.service.revocations() == [{"id": grant, "state": "pending"}]
    rig.advance(renew_at - 1)
    assert rig.service.revocations() == [{"id": grant, "state": "pending"}]
    rig.advance(1)
    assert rig.service.revocations() == [{"id": grant, "state": "complete"}]


def test_a_proven_replacement_can_complete_revocation_without_signing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.authority.sign("c1", challenge(rig, begin(rig, "c1")))
    replacement = challenge(rig, begin(rig, "c2"))
    grant = "grant:claude-code-1"
    assert rig.service.revoke("grants", grant) == "pending"
    assert rig.authority.sign("c2", replacement)["refused"]["field"] == "grant"
    assert rig.service.revocations() == [{"id": grant, "state": "complete"}]
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1


def test_revocation_waits_for_admissions_from_the_previous_grant_revision(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, _, request = interlocked(rig)
    rig.authority.sign("d1", challenge(rig, rig.authority.begin(request)))
    rig.service.put_grant(record("grant.json"))
    assert rig.service.revoke("grants", "grant:claude-code-1") == "pending"


def test_revocation_survives_an_authority_restart_with_a_new_clock_epoch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(tmp_path)
    signed = rig.authority.sign("c1", challenge(rig, begin(rig, "c1")))
    grant = "grant:claude-code-1"
    assert rig.service.revoke("grants", grant) == "pending"
    monkeypatch.setattr("neuromast.gateway.authority._CLOCK_EPOCH", "restarted")
    rig.wall.ms += 86_400_000
    elapsed = Wall(10)
    reopened = Service(tmp_path / "authority.db", rig.wall, monotonic=elapsed)
    try:
        console = Console(reopened, 8000)
        assert "grant:claude-code-1 — pending" in console.page()
        length = signed["adm"]["end"] - rig.node_clock.ms
        elapsed.ms += (length * 101 + 99) // 100 + 1
        assert "grant:claude-code-1 — complete" in console.page()
    finally:
        reopened.close()


def test_a_window_approval_bound_to_another_grant_digest_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    changed = record("grant.json") | {"purpose": "Something else"}
    rig.service.put_grant(changed | {"digest": record_digest(changed)})
    assert begin(rig, "c1")["refused"]["field"] == "armed.approval"


def test_an_old_call_is_not_liveness_for_a_new_admission(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.authority.seen(AGENT)
    rig.wall.ms += 6000
    request = {"principal": AGENT, "cmd": "c1", "target": LAMP, "args": {"for_ms": 400}}
    assert rig.authority.begin(request | {"origin": "direct"})["refused"]["field"] == "liveness"


def test_wall_time_alone_cannot_keep_an_old_call_fresh(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    elapsed = Wall(10)
    rig.service.monotonic = elapsed
    rig.authority.seen(AGENT)
    elapsed.ms += 5001
    rig.wall.ms -= 500
    request = {"principal": AGENT, "cmd": "c1", "target": LAMP, "args": {"for_ms": 400}}
    assert rig.authority.begin(request | {"origin": "direct"})["refused"]["field"] == "liveness"


def acting(rig: Rig) -> dict[str, Any]:
    rehearse(rig, record("rule-acting.json"))
    rig.service.put_approval(record("approval-rule.json"))
    return record("rule-acting.json")


def rule_begin(rig: Rig, rule: dict[str, Any], for_ms: int = 250) -> dict[str, Any]:
    request = {"principal": AGENT, "cmd": "r1", "target": LAMP, "args": {"for_ms": for_ms}}
    return rig.authority.begin(request | {"origin": "rule", "rule": rule})


def test_an_acting_rule_is_admitted_on_the_approval_of_its_digest(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert "challenge" in rule_begin(rig, acting(rig))


@pytest.mark.parametrize("hazard", ["damaging", "injurious"])
def test_unsafe_acting_rules_cannot_be_approved(tmp_path: Path, hazard: str) -> None:
    rig = Rig(tmp_path)
    rule = record("rule-acting.json")
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    description = installed()
    description["actions"]["lamp"]["nm:site"]["class"] = hazard
    rig.service.put_thing(description)
    with pytest.raises(ValueError, match="acting rule"):
        rig.service.put_approval(record("approval-rule.json") | {"class": hazard})


@pytest.mark.parametrize("enforcer", ["guard:lamp", "instrument"])
def test_damaging_rule_cannot_be_approved_without_shadow(tmp_path: Path, enforcer: str) -> None:
    rig = Rig(tmp_path)
    rule = record("rule-acting.json")
    del rule["tunable"], rule["tuned"]
    rule["digest"] = record_digest(rule)
    approval = record("approval-rule.json")
    del approval["tunable"]
    approval |= {"class": "damaging", "subject_digest": rule["digest"]}
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:site"].update({"class": "damaging", "enforcer": enforcer})
    action["nm:interlocks"] = ["cover"]
    rig.service.put_thing(description)
    with pytest.raises(ValueError, match="completed shadow period"):
        rig.service.confirm_rule_shadow(rule, rig.wall.ms - 1000, rig.wall.ms + 1)
    with pytest.raises(ValueError, match="acting rule"):
        rig.service.put_approval(approval)


@pytest.mark.parametrize("interlock", [False, True])
def test_injurious_acting_rules_are_refused_even_with_qualifying_evidence(
    tmp_path: Path, interlock: bool
) -> None:
    rig = Rig(tmp_path)
    rule = record("rule-acting.json")
    del rule["tunable"], rule["tuned"]
    approval = record("approval-rule.json")
    del approval["tunable"]
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:site"].update({"class": "injurious", "enforcer": "guard:lamp"})
    if interlock:
        action["nm:interlocks"] = ["cover"]
    else:
        rule["inputs"][0]["attest"] = "signed"
        description["nm:site"]["attest"] = "signed"
    rule["digest"] = record_digest(rule)
    rig.service.put_thing(description)
    rig.service.confirm_rule_shadow(rule, rig.wall.ms - 1000, rig.wall.ms)
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    with pytest.raises(ValueError, match="acting rule"):
        rig.service.put_approval(
            approval | {"class": "injurious", "subject_digest": rule["digest"]}
        )


@pytest.mark.parametrize("hazard", ["damaging", "injurious"])
def test_an_existing_rule_approval_cannot_sign_after_reclassification(
    tmp_path: Path,
    hazard: str,
) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    reply = challenge(rig, rule_begin(rig, rule))
    description = installed()
    description["actions"]["lamp"]["nm:site"]["class"] = hazard
    rig.service.put_thing(description)
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"][0]["class_max"] = hazard
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, LAMP)
    expected = "class" if hazard == "injurious" else "approval"  # injurious: never signed
    assert rig.authority.sign("r1", reply)["refused"]["field"] == expected


@pytest.mark.parametrize(
    ("enforcer", "interlock", "every_branch", "signed_device", "allowed"),
    [
        ("guard:lamp", False, True, True, True),
        ("guard:lamp", False, False, True, False),
        ("guard:lamp", False, True, False, False),
        ("instrument", True, False, False, True),
        ("device", True, True, True, False),
    ],
)
def test_damaging_rule_needs_measured_evidence_on_each_firing_path_or_an_interlock(
    tmp_path: Path,
    enforcer: str,
    interlock: bool,
    every_branch: bool,
    signed_device: bool,
    allowed: bool,
) -> None:
    rig = Rig(tmp_path)
    rule = record("rule-acting.json")
    button = rule["inputs"][0] | {"attest": "signed", "ref": "basil/button"}
    other = button | {"id": "other", "kind": "inferred"}
    rule["inputs"] = [button, other]
    measured = rule["condition"]
    inferred = {"input": "other", "op": "eq", "value": True}
    both = {"all": [measured, inferred]}
    alternate = measured | {"id": "alternate_press"}
    rule["condition"] = {"any": [both, alternate if every_branch else inferred]}
    del rule["tunable"], rule["tuned"]
    rule["digest"] = record_digest(rule)
    approval = record("approval-rule.json")
    del approval["tunable"]
    approval |= {"class": "damaging", "subject_digest": rule["digest"]}
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:site"].update({"class": "damaging", "enforcer": enforcer})
    if interlock:
        action["nm:interlocks"] = ["cover"]
    if signed_device:
        description["nm:site"]["attest"] = "signed"
    rig.service.put_thing(description)
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    rig.service.confirm_rule_shadow(rule, rig.wall.ms - 1000, rig.wall.ms)
    if not allowed:
        with pytest.raises(ValueError, match="acting rule"):
            rig.service.put_approval(approval)
        return
    # The history advertises the requested identity. The authority still consults its
    # own installed device record above when checking every branch or the interlock.
    rig.link.description["nm:site"]["attest"] = "signed"
    rehearse(rig, rule)
    rig.service.put_approval(approval)
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"][0]["class_max"] = "damaging"
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, LAMP)
    result = challenge(rig, rule_begin(rig, rule))
    assert "adm" in rig.authority.sign("r1", result)


def test_a_damaging_rule_requires_the_installed_output_to_still_match_at_signing(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    description = installed()
    action = description["actions"]["lamp"]
    action["nm:site"].update({"class": "damaging", "enforcer": "guard:lamp"})
    action["nm:interlocks"] = ["cover"]
    rig.service.put_thing(description)
    rule = record("rule-acting.json")
    del rule["tunable"], rule["tuned"]
    rule["digest"] = record_digest(rule)
    approval = record("approval-rule.json")
    del approval["tunable"]
    rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    rig.service.confirm_rule_shadow(rule, rig.wall.ms - 1000, rig.wall.ms)
    rehearse(rig, rule)
    rig.service.put_approval(approval | {"class": "damaging", "subject_digest": rule["digest"]})
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"][0]["class_max"] = "damaging"
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, LAMP)
    result = challenge(rig, rule_begin(rig, rule))
    action["nm:site"]["enforcer"] = "guard:replacement"
    rig.service.put_thing(description)
    assert rig.authority.sign("r1", result)["refused"]["field"] == "approval"


def test_a_rule_whose_digest_does_not_recompute_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    rule["effect"]["then"]["args"] = {"for_ms": 500}
    assert rule_begin(rig, rule)["refused"]["field"] == "approval"


def test_a_tuned_value_outside_its_range_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig) | {"tuned": {"cooldown_ms": 500}}
    refused = rule_begin(rig, rule)["refused"]
    assert (refused["reason"], refused["field"]) == ("out_of_range", "cooldown_ms")


def test_a_total_spent_in_the_services_own_tally_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rule = acting(rig)
    for n in range(20):
        rig.service.db.execute(
            "INSERT INTO tally VALUES (?, ?, ?, ?)",
            (
                f"x{n}",
                f"rule:approval:basil-button-1:{rig.wall.ms // 86_400_000}",
                rig.wall.ms,
                250,
            ),
        )
    refused = rule_begin(rig, rule)["refused"]
    assert (refused["reason"], refused["field"]) == ("over_budget", "approval.max_starts")


def test_the_authority_interface_offers_no_way_to_approve(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for op in ("approve", "put_approval", "put_grant", "revoke", "pair", "confirm_rule_shadow"):
        assert "error" in rig.service.handle({"op": op})
    queued = rig.authority.ask("rule", "act", AGENT, LAMP, record("rule-acting.json"))
    assert queued.startswith("pending:") and rig.authority.approvals() == [
        record("approval-window.json")
    ]


def test_the_authority_interface_hands_over_the_link_key_and_never_the_secret(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    assert rig.authority.link_key(THING) == LINK


def test_the_service_runs_as_its_own_process(tmp_path: Path) -> None:
    # macOS sandboxes can permit socketpair while denying filesystem socket binds.
    with (
        tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe,
    ):
        try:
            probe.bind(str(Path(directory) / "probe"))
        except PermissionError:
            pytest.skip("sandbox denies Unix socket binds")
    child = ChildProcess(tmp_path / "authority.db")
    try:
        client = AuthorityClient(child)
        assert client.account == "shared_account"  # the same account, until it is given its own
        assert client.grants() == [] and child.process.pid != os.getpid()
        with pytest.raises(PermissionError):
            UnixSocket(child.path, os.geteuid() + 1).call({"op": "hello"})
    finally:
        child.close()


def test_output_adapter_cannot_use_an_agent_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    thing = installed()
    thing["nm:site"]["binding"] = "stdio/nm05"
    rig.service.put_thing(thing)
    agent_uid = os.geteuid() + 1000
    monkeypatch.setattr(rig.service, "agent_uids", frozenset({agent_uid}), raising=False)
    identity = pwd.struct_passwd(("agent", "", agent_uid, 1000, "", "/", "/bin/false"))

    def lookup(_name: str) -> pwd.struct_passwd:
        return identity

    monkeypatch.setattr(pwd, "getpwnam", lookup)
    plan = Launch(THING, ("/bin/false",), {"launched_by": "authority"}, {}, "agent", "driver")
    with pytest.raises(PermissionError, match="agent"):
        rig.service.start_adapter(plan, tmp_path, gateway_uid=os.geteuid() + 1)


def test_authority_child_stdout_is_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    popen = subprocess.Popen

    def noisy_child(
        _command: list[str], *, stdin: int, stdout: int | None = None, **_identity: object
    ) -> subprocess.Popen[bytes]:
        return popen(
            [
                sys.executable,
                "-c",
                "import sys; print('stray stdout'); print('diagnostic', file=sys.stderr)",
            ],
            stdin=stdin,
            stdout=stdout,
        )

    def hello(child: ChildProcess, _message: Mapping[str, object]) -> dict[str, int]:
        return {"pid": child.process.pid, "uid": os.geteuid()}

    monkeypatch.setattr(subprocess, "Popen", noisy_child)
    monkeypatch.setattr(ChildProcess, "call", hello)
    child = ChildProcess(tmp_path / "authority.db")
    try:
        assert child.process.wait(timeout=5) == 0
        out, err = capfd.readouterr()
        assert out == "" and err == "diagnostic\n"
    finally:
        child.close()


def test_kernel_peer_credentials_reject_an_unexpected_uid() -> None:
    left, right = socket.socketpair()
    with left, right:
        require_peer(left, os.geteuid())
        with pytest.raises(PermissionError):
            require_peer(right, os.geteuid() + 1)


def test_the_socket_server_refuses_the_wrong_gateway_uid() -> None:
    from threading import Thread

    from neuromast.gateway.local_socket import SocketServer

    handled: list[dict[str, Any]] = []

    def handle(message: dict[str, Any]) -> dict[str, Any]:
        handled.append(message)
        return {}

    with tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory:
        path = Path(directory) / "rpc"
        try:
            server = SocketServer(path, os.geteuid() + 1, handle)
        except PermissionError:
            pytest.skip("sandbox denies Unix socket binds")
        with server:
            thread = Thread(target=server.handle_request)
            thread.start()
            try:
                with pytest.raises(OSError):
                    UnixSocket(path, os.geteuid()).call({"op": "hello"})
            finally:
                thread.join(timeout=5)
    assert not thread.is_alive() and not handled


def test_only_the_authority_and_console_modules_import_device_keys() -> None:
    signing = {"authority_key", "auth_tag", "renew_tag", "pair_proof", "challenge_proof"}
    for path in GATEWAY.glob("*.py"):
        imports = [
            n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.ImportFrom)
        ]
        names = {alias.name for node in imports for alias in node.names}
        modules = {(node.level, node.module) for node in imports}
        if path.stem not in ("authority", "authority_service", "console"):
            assert not names & signing, path.name
            assert (1, "authority") not in modules, path.name


def test_pairing_keeps_s_in_the_service_after_the_nodes_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    fresh = SimPort(Clock(1000), Memory())
    fresh.node.open_window()
    compare = Mock(wraps=keys.same_tag)
    monkeypatch.setattr(authority, "same_tag", compare, raising=False)
    thing = rig.service.pair(fresh, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
    compare.assert_called_once()
    assert (
        thing == fresh.node.thing
        and len(rig.service.handle({"op": "link_key", "thing": thing})["link"]) == 64
    )


def test_pairing_outside_the_window_keeps_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(PermissionError):
        rig.service.pair(SimPort(Clock(1000), Memory()), "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
