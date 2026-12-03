"""Hold and renewal tests use the simulated plant and a local supervisor gesture."""

from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.records import errors, record_digest

from ..support import THING
from .rig import AGENT, Rig, installed, record


def configure_hold(rig: Rig, ref: str) -> str:
    target = f"{THING}/{ref}"
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    action = installed()["actions"][ref]
    grant["effects"].append(
        {
            "target": target,
            "budget_key": action["nm:site"]["budget_key"],
            "class_max": "benign",
            "holds": True,
            "max_starts_per_day": 10,
            "max_total": {"on_ms_per_day": 10000},
        }
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    return target


def hold(rig: Rig, target: str, cmd: str, **args: int | bool) -> dict[str, Any]:
    return dict(rig.gateway.request(AGENT, rig.ask(cmd, 1) | {"target": target, "args": args}))


def renew(rig: Rig, cmd: str) -> dict[str, Any]:
    return dict(rig.gateway.request(AGENT, {"action": "renew", "cmd": cmd}))


def test_hold_needs_a_local_gesture_and_lost_renew_reply_is_settled_from_health(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    refused = hold(rig, target, "no-supervisor", on=True)
    assert refused["refused"]["field"] == "liveness"
    rig.service.confirm_presence(AGENT, target)
    started = hold(rig, target, "hold", on=True)
    assert started["state"] == "running"
    assert not errors(started, "tools/nm_request.result.json")
    rig.advance(400)
    rig.cable.lose.add("renew")
    extended = renew(rig, "hold")
    assert extended["state"] == "running"
    assert extended["until_ms"] == started["until_ms"] + 400
    assert rig.gateway.executor.today(target, rig.wall.ms) == (1, 2400)
    assert rig.service.db.execute("SELECT SUM(on_ms) FROM tally").fetchone()[0] == 2400
    assert rig.port.node.holds["glow"]["end"] == 102400
    assert renew(rig, "hold")["refused"]["field"] == "adm.end"
    rig.advance(2000)
    rig.gateway.tick()
    assert rig.port.plant.outputs["glow"] is None


def test_a_replacement_keeps_continuous_on_time_and_safe_write_ends_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "dimmer")
    rig.service.confirm_presence(AGENT, target)
    initial = hold(rig, target, "level-1", level_pct=20)
    assert initial["state"] == "running"
    rig.advance(500)
    rig.service.confirm_presence(AGENT, target)
    assert hold(rig, target, "level-2", level_pct=30)["state"] == "running"
    rig.gateway.tick()
    old = rig.gateway.executor.command("level-1")
    assert old is not None and old["state"] == "cancelled"
    rig.advance(600)
    rig.service.confirm_presence(AGENT, target)
    refused = hold(rig, target, "level-3", level_pct=40)
    assert refused["refused"]["reason"] == "out_of_range"
    assert rig.port.plant.outputs["dimmer"] == {"level_pct": 30}
    assert hold(rig, target, "off", level_pct=0)["state"] == "completed"
    assert rig.port.plant.outputs["dimmer"] is None


@pytest.mark.parametrize("method", ["begin", "sign"])
def test_a_revoked_grant_cannot_admit_a_hold(tmp_path: Path, method: str) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, target)
    if method == "sign":
        from neuromast.contract.messages import Result

        asked = rig.authority.begin(
            {
                "principal": AGENT,
                "cmd": "hold",
                "target": target,
                "args": {"on": True},
                "origin": "direct",
            }
        )
        response = rig.drivers.call(THING, "challenge", asked["challenge"])
        assert isinstance(response, Result)
        rig.service.revoke("grants", "grant:claude-code-1")
        assert rig.authority.sign("hold", response.result)["refused"]["field"] == "grant"
    else:
        rig.service.revoke("grants", "grant:claude-code-1")
        assert hold(rig, target, "hold", on=True)["refused"]["field"] == "principal"
    assert rig.port.plant.outputs["glow"] is None


def test_a_renewal_waits_for_an_unresolved_command_on_the_same_output(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, target)
    assert hold(rig, target, "hold", on=True)["state"] == "running"
    budget = installed()["actions"]["glow"]["nm:site"]["budget_key"]
    reservation = {"budget_key": budget, "amount": {"on_ms": 0}, "state": "held"}
    body = {"cmd": "x1", "target": target, "args": {"on": False}, "canonical": "on=b:0"}
    rig.journal.append(  # a write left dispatching that the node cannot answer for
        "command",
        body | {"principal": AGENT, "state": "dispatching", "reservation": reservation},
        key="x1",
    )
    rig.advance(400)
    fenced = renew(rig, "hold")
    assert (fenced["refused"]["reason"], fenced["refused"]["retry"]) == (
        "fenced",
        "after_reconcile",
    )


def test_an_unresolved_renewal_fences_the_output_until_its_lease_end_is_read(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, target)
    assert hold(rig, target, "hold", on=True)["state"] == "running"
    write = rig.cable.write

    def losing_health_after_renew(data: bytes) -> None:
        write(data)
        if b'"method":"renew"' in data:
            rig.cable.lose.add("health")  # and the health read that would settle it

    rig.cable.write = losing_health_after_renew  # type: ignore[method-assign]
    rig.advance(400)
    rig.cable.lose.add("renew")
    assert renew(rig, "hold")["state"] == "unknown"
    view = rig.gateway.executor.command("hold")
    assert view is not None and view["state"] == "running"  # the hold's first receipt
    rig.service.confirm_presence(AGENT, target)
    fenced = hold(rig, target, "next", on=True)
    assert (fenced["refused"]["reason"], fenced["refused"]["retry"]) == (
        "fenced",
        "after_reconcile",
    )
    rig.cable.lose = set()
    rig.service.confirm_presence(AGENT, target)
    reached = hold(rig, target, "next-2", on=True)  # the device's own budget answers now
    assert (reached["refused"]["enforcer"], reached["refused"]["reason"]) == (
        "device",
        "over_budget",
    )
    settled = rig.journal.last("renewal_result", "hold")
    assert settled is not None and settled.body["lease_end"] == 102400  # the renewal took
    assert settled.body["on_ms"] == 400


@pytest.mark.parametrize(
    ("loss", "state", "why"),
    [("expiry", "cancelled", "no_lease"), ("reboot", "unknown", "new_boot")],
)
@pytest.mark.parametrize("reply", ["lost", "heard"])
def test_a_hold_whose_end_was_not_heard_is_read_back_by_cmd(
    tmp_path: Path, loss: str, state: str, why: str, reply: str
) -> None:
    """Recovery records the lease end and distinguishes a reboot from cancellation."""
    rig = Rig(tmp_path)
    target = configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, target)
    if reply == "lost":
        rig.cable.lose.add("write")
    assert hold(rig, target, "hold", on=True)["state"] == "running"
    rig.cable.lose.clear()
    lease = rig.gateway.executor.journal.last("lease_end", "hold")
    assert (lease is None) == (reply == "lost")
    rig.advance(3000)
    if loss == "reboot":
        rig.port.reboot()
        rig.gateway.tick()  # detect loss of the old session
    else:
        rig.port.node.poll()  # the node's lease_expired notice is lost
    rig.gateway.tick()
    view = rig.gateway.executor.command("hold")
    assert view is not None and view["state"] == state
    assert ("basis" in view) == (state != "unknown")
    ended = rig.journal.last("outcome", "hold")
    assert ended is not None and ended.body["health"]["why"] == why
