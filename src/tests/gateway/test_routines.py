"""A timed routine replays with outputs inhibited before its owner can approve it."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from neuromast.contract.messages import Result
from neuromast.gateway.console import Console
from neuromast.gateway.driver_host import Reply, Session
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors, record_digest
from neuromast.gateway.routines import step_cmd
from neuromast.mcp.server import build_server
from neuromast.mcp.tools import Tools
from neuromast.wiring import Local, Opened, token_digest

from .rig import AGENT, LAMP, READER, THING, Rig, record, rehearse
from .test_artifacts import call as artifact_call
from .test_artifacts import grant_build, owner_console
from .test_artifacts import install as install_artifact
from .test_holds import configure_hold
from .test_loss_matrix import BUDGET_REFILL_MS


def routine_rig(tmp_path: Path, *, trusted_read: bool = True) -> Rig:
    rig = Rig(tmp_path)
    rig.gateway.executor.monotonic = rig.wall
    if trusted_read:
        # Stand in for an authority-owned input session with the paired simulator.
        def source(thing: str) -> Session | None:
            return rig.session if thing == THING else None

        rig.service._routine_evidence.source = source  # pyright: ignore[reportPrivateUsage]
    return rig


class Offline:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def call(self, message: Mapping[str, object]) -> dict[str, Any]:
        self.calls.append(message.get("op"))
        raise ConnectionError("simulated authority is offline")


def install_routine(rig: Rig, identity: str) -> str:
    """Prepare the simulated build approval and locally reset after installation."""
    grant = rig.gateway.grant(AGENT)
    assert grant is not None
    if "build" not in grant["scopes"]:
        changed = grant | {"scopes": [*grant["scopes"], "build"]}
        grant_digest = record_digest(changed)
        rig.service.put_grant(changed | {"digest": grant_digest})
        window = record("approval-window.json")
        rig.service.put_approval(window | {"subject_digest": grant_digest})
    staged = artifact_call(rig, "stage", kind="routine", source=identity)
    assert staged["artifact"]["digest"] == identity
    assert artifact_call(rig, "evaluate", digest=identity)["evaluation"]["passed"]
    assert install_artifact(rig, identity)["refused"]["field"] == "approval"
    pending = next(
        p
        for p in rig.service.pending()
        if p["kind"] == "artifact" and p["subject_digest"] == identity
    )
    approval = Console(rig.service, 8765).draft(pending)
    rig.service.record_console_approval(approval)
    rig.port.node.local_stop("all", True)
    installed = install_artifact(rig, identity, approval["id"])
    assert "artifact" in installed and installed["artifact"]["state"] == "installed", installed
    for domain in list(rig.port.node.latched):
        rig.port.node.local_stop(domain, False)
    rig.drivers.health(THING)
    return str(installed["artifact"]["id"])


def approve(rig: Rig, **changes: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    proposal = record("routine-propose-call.json")
    proposal["routine"].update(changes)
    made = rig.gateway.routine(AGENT, proposal)
    rig.gateway.tick()
    replay: Any = rig.gateway.routine(AGENT, {"action": "test", "id": made["id"]})
    assert replay["replay"]["passed"], replay
    pending = next(p for p in rig.service.pending() if p["subject_digest"] == made["digest"])
    approval = Console(rig.service, 8765).draft(pending)
    rig.service.put_approval(approval)
    return {
        "action": "run_routine",
        "routine": install_routine(rig, str(made["digest"])),
        "digest": made["digest"],
        "cmd": "routine-test",
    }, approval


def test_a_routine_replays_retunes_and_runs_with_individual_admissions(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    proposal = record("routine-propose-call.json")
    proposed = proposal["routine"]
    proposed["inputs"] = [{"id": "pulse", "type": "integer", "min": 100, "max": 200}]
    for step in proposed["steps"]:
        if step["do"] == "write":
            step["args_from"] = {"for_ms": "pulse"}
    made = rig.gateway.routine(AGENT, proposal)
    assert not errors(made, "tools/nm_routine.result.json")
    assert rig.service.pending() == []
    digest = str(made["digest"])
    ident = made["id"]
    run: dict[str, Any] = {
        "action": "run_routine",
        "routine": "artifact:three-blinks",
        "digest": digest,
        "cmd": "run-1",
    }
    assert "refused" in rig.gateway.request(AGENT, run | {"cmd": "unapproved"})
    rig.gateway.tick()
    replay: Any = rig.gateway.routine(AGENT, {"action": "test", "id": ident})
    assert replay["replay"]["passed"] and replay["replay"]["outputs_inhibited"]
    assert not errors(replay, "tools/nm_routine.result.json")
    assert rig.cable.writes == 0
    (pending,) = rig.service.pending()
    approval = Console(rig.service, 8765).draft(pending)
    rig.service.put_approval(approval | {"tunable": {"value:pulse": {"min": 120, "max": 180}}})
    assert install_routine(rig, digest) == run["routine"]
    tune = {"action": "retune", "id": ident, "digest": digest}
    bad: Any = rig.gateway.routine(AGENT, tune | {"tuned": {"value:pulse": 201}})
    assert bad["refused"]["reason"] == "out_of_range"
    tighter: Any = rig.gateway.routine(AGENT, tune | {"tuned": {"value:pulse": 190}})
    assert tighter["refused"]["bound"] == "approval"
    changed: Any = rig.gateway.routine(AGENT, tune | {"tuned": {"value:pulse": 150}})
    assert not errors(changed, "tools/nm_routine.result.json")
    assert changed["digest"] == digest
    supplied: Any = rig.gateway.request(
        AGENT, run | {"cmd": "out-of-range", "inputs": {"pulse": 181}}
    )
    assert supplied["refused"]["bound"] == "approval"
    accepted = rig.gateway.request(AGENT, run)
    assert not errors(accepted, "tools/nm_request.result.json")
    assert accepted["state"] == "accepted"
    # Progress waits against the authority's conservative signed deadline, with
    # new authenticated calls during the waits.
    for _ in range(20):
        rig.gateway.tick()
        rig.advance(200)
        rig.gateway.describe(AGENT, {})
    assert rig.cable.writes == 3, rig.gateway.executor.command("run-1")
    outcome: Any = rig.gateway.request(AGENT, run)
    assert outcome["state"] == "completed" and outcome["dup"] is True
    observed: Any = rig.gateway.observe(AGENT, {"mode": "command", "cmd": "run-1"})
    assert observed["command"]["state"] == "completed"
    collision = rig.pulse("run-1")
    assert collision["refused"]["reason"] == "command_conflict"
    assert rig.cable.writes == 3
    assert rig.service.db.execute(
        "SELECT COUNT(*), SUM(on_ms) FROM routine_charges"
    ).fetchone() == (3, 450)

    second = run | {"cmd": "run-2"}
    assert rig.gateway.request(AGENT, second)["state"] == "accepted"
    rig.gateway.tick()
    assert rig.gateway.request(AGENT, second)["state"] == "failed"
    denied = rig.gateway.executor.command(step_cmd("run-2", 1))
    assert denied is not None and denied["refused"]["reason"] == "over_budget"
    assert denied["refused"]["enforcer"] == "authority"
    assert rig.cable.writes == 3


def test_a_rule_keeps_its_approved_routine_digest_and_charges_both_approvals(
    tmp_path: Path,
) -> None:
    rig = routine_rig(tmp_path)
    rig.service.direct_account_isolated = False
    console = Console(rig.service, 8765)
    proposal = record("routine-propose-call.json")
    proposed = proposal["routine"]
    proposed["steps"] = [next(s for s in proposed["steps"] if s["do"] == "write")]
    made = rig.gateway.routine(AGENT, proposal)
    rig.gateway.routine(AGENT, {"action": "test", "id": made["id"]})
    (pending,) = rig.service.pending()
    rig.service.put_approval(console.draft(pending))
    rule = record("rule-acting.json")
    for key in ("state", "digest", "revision", "approval", "tuned"):
        rule.pop(key)
    then = rule["effect"]["then"]
    del then["args"]
    then["routine"] = install_routine(rig, str(made["digest"]))
    ruled: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": rule})
    assert "refused" not in ruled, ruled
    rehearse(rig, ruled["rule"])
    pending = next(p for p in rig.service.pending() if p["kind"] == "rule")
    rig.service.put_approval(console.draft(pending))
    rig.gateway.tick()
    assert rig.gateway.routine(AGENT, {"action": "status", "id": ruled["id"]})["state"] == "armed"

    rig.port.plant.button = True
    rig.advance(1000)
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    assert rig.cable.writes == 1

    keys = [r[0] for r in rig.service.db.execute("SELECT key FROM tally")]
    assert any(k.startswith("routine:approval:") for k in keys)
    assert any(k.startswith("rule:approval:") for k in keys)

    updated = dict(proposed) | {"label": "Revised routine"}
    revised = rig.gateway.routine(AGENT, {"action": "propose", "routine": updated})
    assert revised["digest"] != made["digest"]
    rig.advance(1000)
    rig.gateway.tick()
    rig.gateway.routine(AGENT, {"action": "test", "id": revised["id"]})
    latest = next(p for p in rig.service.pending() if p["subject_digest"] == revised["digest"])
    rig.service.put_approval(console.draft(latest))
    assert install_routine(rig, str(revised["digest"])) == then["routine"]
    rig.port.plant.button = False
    rig.advance(2000)
    rig.gateway.tick()
    rig.advance(2000)
    rig.gateway.tick()
    rig.port.plant.button = True
    rig.advance(1000)
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    rejected = [
        r.body["refused"]
        for r in rig.journal.entries(kinds=("receipt",))
        if r.body.get("target") == "routine:three-blinks" and "refused" in r.body
    ]
    assert any(r["field"] == "routine" and r["enforcer"] == "authority" for r in rejected)
    assert rig.cable.writes == 1


@pytest.mark.parametrize("changed", ["digest", "steps", "inputs", "approval_class", "producers"])
def test_authority_rechecks_the_routine_and_approved_terms(tmp_path: Path, changed: str) -> None:
    rig = routine_rig(tmp_path)
    original = record("routine.json")["steps"]
    if changed == "producers":
        run, approval = approve(rig, steps=original[:2])
        assert rig.gateway.request(AGENT, run)["state"] == "accepted"
        assert not rig.authority.routine_step(run["cmd"], 0)
        index = 1
    else:
        run, approval = approve(rig, steps=[original[1]])
        assert rig.gateway.request(AGENT, run)["state"] == "accepted"
        index = 0
    pending = next(p for p in rig.service.pending() if p["id"].startswith("pending:routine:"))
    routine: dict[str, Any] = pending["record"]
    cmd = step_cmd(run["cmd"], index)
    message = {
        "origin": "routine",
        "principal": AGENT,
        "target": LAMP,
        "cmd": cmd,
        "args": {"for_ms": 200},
        "step": index,
        "run": run["cmd"],
        "routine": routine,
        "approval": approval["id"],
        "inputs": {},
    }
    if changed == "digest":
        routine["digest"] = "sha256:" + "0" * 64
        bad: Any = rig.gateway.request(
            AGENT, run | {"cmd": "bad-digest", "digest": routine["digest"]}
        )
        assert bad["refused"]["reason"] == "stale_revision"
    elif changed == "steps":
        routine["steps"][index]["args"]["for_ms"] = 400
        message["args"] = {"for_ms": 400}
    elif changed == "inputs":
        message["inputs"] = {"unknown": 400}
    elif changed == "approval_class":
        rig.service.put_approval(approval | {"class": "damaging"})
    else:
        rig.service.put_approval(approval | {"producers": []})
    refused = rig.authority.begin(message)["refused"]
    assert refused["enforcer"] == "authority" and refused["field"] == "approval"
    assert rig.cable.writes == 0
    assert rig.service.db.execute("SELECT COUNT(*) FROM routine_charges").fetchone() == (0,)


@pytest.mark.parametrize("loss", ["stop", "finish_step"])
@pytest.mark.parametrize("failure", ["disconnected", "revoked"])
def test_authority_loss_cancels_future_steps_and_applies_declared_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loss: str, failure: str
) -> None:
    rig = routine_rig(tmp_path)
    run, approval = approve(rig, on_loss=loss)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    assert rig.port.plant.outputs["lamp"] == {"for_ms": 200}

    with monkeypatch.context() as cut:
        if failure == "disconnected":
            cut.setattr(rig.authority, "transport", Offline())
        else:
            rig.service.revoke("approvals", approval["id"])
        rig.gateway.tick()

    assert rig.gateway.request(AGENT, run)["state"] == "cancelled"
    assert (rig.port.plant.outputs["lamp"] is None) == (loss == "stop")
    rig.advance(1000)
    rig.gateway.tick()
    assert rig.port.plant.outputs["lamp"] is None
    assert rig.cable.writes == 1


@pytest.mark.parametrize("lost_reply", [False, True])
def test_stopping_during_a_wait_cancels_the_rest_of_the_routine(
    tmp_path: Path, lost_reply: bool
) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, on_loss="finish_step")
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    rig.advance(200)
    rig.gateway.tick()
    if lost_reply:
        rig.cable.lose.add("stop")
    stop = rig.gateway.request(AGENT, {"action": "stop", "scope": LAMP, "cmd": "stop-run"})
    assert stop["state"] == ("unknown" if lost_reply else "safe")
    assert rig.gateway.request(AGENT, run)["state"] == "cancelled"
    # Reset the node before the next step was due. The cancelled gateway run stays cancelled.
    rig.port.node.local_stop("lamp", False)
    rig.drivers.health(LAMP.rpartition("/")[0])
    rig.advance(1000)
    rig.gateway.tick()
    assert rig.cable.writes == 1


def test_stop_not_reached_cancels_pending_steps_after_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(
        rig,
        steps=[
            {"do": "wait", "ms": 800},
            {"do": "write", "target": LAMP, "args": {"for_ms": 100}},
        ],
    )
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    call = rig.session.call

    def stop_not_reached(method: str, params: Mapping[str, object]) -> Reply:
        if method != "stop":
            return call(method, params)
        # Model an instrument that latched inhibition but could not reach its safe state.
        # Discard the node event so only the stop reply can cancel the scheduler.
        rig.port.node.local_stop("lamp", True)
        result = {
            "cmd": "stop-run",
            "state": "not_reached",
            "latched": True,
            "basis": "native",
            "rev": rig.port.node.rev,
        }
        assert not errors(result, "methods.schema.json", "stop.result")
        return Result(1, result)

    with monkeypatch.context() as scripted:
        scripted.setattr(rig.session, "call", stop_not_reached)
        stop = rig.gateway.request(AGENT, {"action": "stop", "scope": LAMP, "cmd": "stop-run"})
    assert (stop["state"], stop["latched"], stop["basis"]) == ("not_reached", True, "native")
    assert not errors(stop, "tools/nm_request.result.json")
    assert rig.link.latched == ["lamp"]
    parent = rig.gateway.executor.command(run["cmd"])

    rig.port.node.local_stop("lamp", False)
    rig.drivers.health(THING)
    rig.advance(1000)
    rig.gateway.describe(AGENT, {})
    rig.gateway.tick()
    assert rig.cable.writes == 0
    assert parent is not None and parent["state"] == "cancelled"


def test_routine_cannot_reuse_a_matching_direct_command(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, steps=[{"do": "write", "target": LAMP, "args": {"for_ms": 100}}])
    child = step_cmd(run["cmd"], 0)
    assert rig.pulse(child, 100)["state"] == "running"
    rig.advance(100)
    rig.gateway.tick()
    direct = rig.gateway.executor.command(child)
    assert direct is not None and direct["state"] == "completed"
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"

    rig.gateway.tick()

    assert rig.gateway.request(AGENT, run)["state"] == "failed"
    rejected = rig.journal.last("receipt", child)
    assert rejected is not None and rejected.body["refused"]["reason"] == "command_conflict"
    retry = rig.pulse(child, 100)
    assert retry["state"] == "completed" and retry["dup"] is True
    assert retry["receipt"] == direct["receipt"]
    assert rig.cable.writes == 1
    assert rig.service.db.execute("SELECT COUNT(*) FROM routine_charges").fetchone() == (0,)


def test_local_stop_cancels_a_routine_with_an_active_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, on_loss="finish_step")
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    event = b"".join(rig.port.node.local_stop("lamp", True))
    assert rig.port.plant.outputs["lamp"] is None
    read = rig.port.read
    with monkeypatch.context() as local:
        local.setattr(rig.port, "read", lambda: event + read())
        rig.gateway.tick()
    assert rig.gateway.request(AGENT, run)["state"] == "cancelled"
    rig.advance(1000)
    rig.gateway.tick()
    assert rig.cable.writes == 1


def test_a_routine_hold_cannot_be_renewed_as_a_direct_command(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    target = configure_hold(rig, "glow")
    run, _ = approve(
        rig,
        steps=[{"do": "write", "target": target, "args": {"on": True}}],
        max_cost={"on_ms": 2000},
    )
    rig.service.confirm_presence(AGENT, target)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    assert rig.port.plant.outputs["glow"] == {"on": True}
    cmd = step_cmd(run["cmd"], 0)
    refused: Any = rig.gateway.request(AGENT, {"action": "renew", "cmd": cmd})
    assert refused["refused"]["field"] == "routine"
    signed = rig.authority.begin(
        {
            "origin": "direct",
            "principal": AGENT,
            "target": target,
            "cmd": cmd,
            "args": {"on": True},
            "renew": True,
        }
    )
    assert signed["refused"]["field"] == "routine"
    assert signed["refused"]["enforcer"] == "authority"


@pytest.mark.anyio
async def test_mcp_stop_reaches_the_node_during_a_full_authority_outage(tmp_path: Path) -> None:
    def open_rig() -> Opened:
        nonlocal rig
        rig = routine_rig(tmp_path)
        Rig.open.remove(rig)
        return rig.gateway, rig.close

    rig: Rig
    local = Local(open_rig, {token_digest("owner-issued-test-token"): AGENT})
    try:
        assert await local.authenticate("owner-issued-test-token") == AGENT
        tools = Tools(local, AGENT)
        run, _ = await local.call(lambda _: approve(rig))
        started = await tools.call("nm_request", run)
        assert not started.is_error and started.structured_content is not None, started
        assert started.structured_content["state"] == "accepted"

        def advance_run(core: Gateway) -> None:
            core.tick()
            assert rig.port.plant.outputs["lamp"] is not None

        await local.call(advance_run)

        offline = Offline()
        await local.call(lambda core: setattr(core.authority, "transport", offline))
        stopped = await tools.call(
            "nm_request", {"action": "stop", "scope": LAMP, "cmd": "offline-stop"}
        )
        assert not stopped.is_error, stopped
        assert await local.call(
            lambda core: "lamp" in core.drivers.links[LAMP.rpartition("/")[0]].latched
        )
        assert await local.call(lambda _: rig.port.plant.outputs["lamp"]) is None
        assert offline.calls == []
    finally:
        local.close()


@pytest.mark.parametrize("loss", ["caller", "provider"])
def test_a_direct_routine_does_not_continue_after_initiator_loss(tmp_path: Path, loss: str) -> None:
    rig = routine_rig(tmp_path)
    write = {"do": "write", "target": LAMP, "args": {"for_ms": 100}}
    run, _ = approve(rig, steps=[write, {"do": "wait", "ms": 1000}, write])
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    assert rig.cable.writes == 1
    if loss == "provider":
        # An earlier call during the wait cannot cover the later write. After the
        # provider drops, the transport's own note polls are the only activity.
        rig.advance(100)
        rig.gateway.describe(AGENT, {})
        rig.gateway.notes(AGENT, None)
    rig.advance(2000)
    rig.gateway.tick()
    assert rig.cable.writes == 1
    rig.advance(3500)
    rig.gateway.tick()
    assert rig.cable.writes == 1
    view = rig.gateway.executor.command(run["cmd"])
    assert view is not None and view["state"] == "cancelled"


@pytest.mark.parametrize("prerequisite", ["wait", "check"])
def test_authority_refuses_a_write_without_its_run_progress(
    tmp_path: Path, prerequisite: str
) -> None:
    rig = routine_rig(tmp_path)
    step = {"do": "write", "target": LAMP, "args": {"for_ms": 200}}
    check = record("routine.json")["steps"][0]
    before = check if prerequisite == "check" else {"do": "wait", "ms": 800}
    run, approval = approve(rig, steps=[before, step], max_run_ms=1500)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    routine = next(p["record"] for p in rig.service.pending() if p["kind"] == "routine")
    response = rig.authority.begin(
        {
            "origin": "routine",
            "principal": AGENT,
            "target": LAMP,
            "args": step["args"],
            "cmd": step_cmd(run["cmd"], 1),
            "step": 1,
            "run": run["cmd"],
            "routine": routine,
            "approval": approval["id"],
            "inputs": {},
            "run_until": rig.wall.ms + 5000,
        }
    )
    assert response["refused"]["enforcer"] == "authority"
    assert rig.cable.writes == 0


def test_authority_expires_a_run_after_its_wait_and_before_its_first_write(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    write = {"do": "write", "target": LAMP, "args": {"for_ms": 200}}
    run, approval = approve(rig, steps=[{"do": "wait", "ms": 800}, write], max_run_ms=1500)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    cmd = run["cmd"]
    assert rig.authority.routine_step(cmd, 0) == {"retry_after_ms": 800}
    rig.advance(800)
    rig.gateway.describe(AGENT, {})
    assert rig.authority.routine_step(cmd, 0) == {}
    assert rig.authority.routine_ready(cmd, 1) == {}

    rig.advance(701)
    rig.gateway.describe(AGENT, {})
    routine = next(p["record"] for p in rig.service.pending() if p["kind"] == "routine")
    response = rig.authority.begin(
        {
            "origin": "routine",
            "principal": AGENT,
            "target": LAMP,
            "args": write["args"],
            "cmd": step_cmd(cmd, 1),
            "step": 1,
            "run": cmd,
            "routine": routine,
            "approval": approval["id"],
            "inputs": {},
        }
    )
    refused = response["refused"]
    assert (refused["reason"], refused["field"], refused["enforcer"]) == (
        "expired",
        "run",
        "authority",
    )
    assert rig.cable.writes == 0


def test_another_authorized_principal_can_repeat_the_parent_command(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    run, _ = approve(rig, steps=[{"do": "write", "target": LAMP, "args": {"for_ms": 100}}])
    grant = record("grant.json") | {"id": "grant:second-host-1", "principal": READER}
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    rig.advance(100)
    rig.gateway.tick()
    duplicate = rig.gateway.request(READER, run)
    assert duplicate["state"] == "completed" and duplicate["dup"] is True
    changed: Any = rig.gateway.request(READER, run | {"inputs": {"changed": True}})
    assert changed["refused"]["reason"] == "command_conflict"
    without_target: dict[str, Any] = grant | {"effects": []}
    rig.service.put_grant(without_target | {"digest": record_digest(without_target)})
    denied: Any = rig.gateway.request(READER, run)
    assert denied["refused"]["reason"] == "denied"
    assert rig.cable.writes == 1


def test_authority_rechecks_placement_before_signing_a_routine_write(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    args = {"for_ms": 100}
    run, approval = approve(rig, steps=[{"do": "write", "target": LAMP, "args": args}])
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    parent = run["cmd"]
    child = step_cmd(parent, 0)
    assert rig.authority.routine_ready(parent, 0) == {}
    routine = next(p["record"] for p in rig.service.pending() if p["kind"] == "routine")
    prepared = rig.authority.begin(
        {
            "origin": "routine",
            "principal": AGENT,
            "target": LAMP,
            "args": args,
            "cmd": child,
            "step": 0,
            "run": parent,
            "routine": routine,
            "approval": approval["id"],
            "inputs": {},
        }
    )
    challenge = rig.drivers.call(THING, "challenge", prepared["challenge"])
    assert isinstance(challenge, Result)

    rig.service.direct_account_isolated = False
    signed = rig.authority.sign(child, challenge.result)
    assert signed == {
        "refused": {
            "reason": "denied",
            "enforcer": "authority",
            "field": "authority",
            "retry": "after_owner",
        }
    }
    assert rig.pulse("shared-direct", 100)["refused"] == signed["refused"]
    shared_run = rig.gateway.request(AGENT, run | {"cmd": "shared-routine"})
    assert shared_run["refused"] == signed["refused"]
    rig.gateway.tick()
    assert rig.cable.writes == 0
    assert rig.service.db.execute("SELECT COUNT(*) FROM routine_charges").fetchone() == (0,)


def test_a_principal_without_hold_permission_cannot_retry_a_held_routine(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    target = configure_hold(rig, "glow")
    run, _ = approve(
        rig,
        steps=[{"do": "write", "target": target, "args": {"on": True}}],
        max_cost={"on_ms": 2000},
    )
    grant = record("grant.json") | {
        "id": "grant:second-host-1",
        "principal": READER,
        "liveness": "observed",
    }
    effect = record("grant.json")["effects"][0] | {
        "target": target,
        "budget_key": rig.link.description["actions"]["glow"]["nm:site"]["budget_key"],
        "holds": True,
    }
    grant["effects"] = [effect]
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, target)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    assert rig.port.plant.outputs["glow"] == {"on": True}
    assert rig.gateway.request(READER, run)["dup"] is True

    grant["effects"] = [effect | {"holds": False}]
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    denied: Any = rig.gateway.request(READER, run)
    assert denied["refused"]["reason"] == "denied"
    assert denied["refused"]["field"] == "target"
    assert rig.cable.writes == 1


@pytest.mark.parametrize("first_action", ["tick", "stop"])
def test_a_device_reboot_makes_the_child_and_parent_unknown_and_fences_the_output(
    tmp_path: Path, first_action: str
) -> None:
    rig = routine_rig(tmp_path, trusted_read=False)
    write = {"do": "write", "target": LAMP, "args": {"for_ms": 200}}
    run, _ = approve(rig, steps=[write, write])
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    child = step_cmd(run["cmd"], 0)
    running = rig.gateway.executor.command(child)
    assert running is not None and running["state"] == "running"
    assert rig.port.plant.outputs["lamp"] is not None
    assert rig.cable.writes == 1

    old_boot = rig.session.boot
    rig.port.reboot()
    rig.session.hello()
    assert rig.session.boot != old_boot
    assert rig.port.plant.outputs["lamp"] is None
    if first_action == "stop":
        transport = rig.authority.transport
        offline = Offline()
        rig.authority.transport = offline
        stopped = rig.gateway.request(
            AGENT, {"action": "stop", "scope": LAMP, "cmd": "reboot-stop"}
        )
        assert stopped["state"] == "safe" and stopped["latched"] is True
        assert "lamp" in rig.link.latched
        assert offline.calls == []
        for cmd in (run["cmd"], child):
            view = rig.gateway.executor.command(cmd)
            assert view is not None and view["state"] == "unknown" and "basis" not in view
        rig.authority.transport = transport
    rig.gateway.tick()

    for cmd in (child, run["cmd"]):
        observed: Any = rig.gateway.observe(AGENT, {"mode": "command", "cmd": cmd})
        assert observed["command"]["state"] == "unknown"
        assert "basis" not in observed["command"]
    retry = rig.gateway.request(AGENT, run)
    assert retry["state"] == "unknown" and retry["dup"] is True
    rig.port.node.local_stop("lamp", False)
    rig.drivers.health(THING)
    assert rig.pulse("after-reboot", 100)["refused"]["reason"] == "fenced"
    assert rig.cable.writes == 1
    assert rig.service.db.execute("SELECT SUM(on_ms) FROM routine_charges").fetchone() == (200,)


def test_authority_rejects_a_prompt_reply_with_an_old_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = routine_rig(tmp_path)
    check, write = record("routine.json")["steps"][:2]
    run, _ = approve(rig, steps=[check, write])
    call = rig.session.call
    old = call("read", {"refs": ["button"]})
    assert isinstance(old, Result) and old.result["pack"] == [{"n": "button", "vb": False}]
    rig.advance(check["max_age_ms"] + 1)

    def delayed(method: str, params: Mapping[str, object]) -> Reply:
        # The first observation of this sequence arrives promptly but was acquired earlier.
        return old if method == "read" and params == {"refs": ["button"]} else call(method, params)

    monkeypatch.setattr(rig.session, "call", delayed)
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    outcome = rig.gateway.executor.command(run["cmd"])
    assert outcome is not None and outcome["state"] == "cancelled"
    assert rig.cable.writes == 0


@pytest.mark.parametrize("trusted_read", [False, True])
def test_authority_does_not_use_the_gateways_measured_fact(
    tmp_path: Path, trusted_read: bool
) -> None:
    rig = routine_rig(tmp_path, trusted_read=trusted_read)
    run, _ = approve(rig, steps=record("routine.json")["steps"][:2])
    # The gateway still has the passing replay sample. Only a fresh authority read
    # can observe the input changing, and an unavailable trusted read must fail closed.
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.port.plant.button = True
    rig.gateway.tick()
    outcome = rig.gateway.executor.command(run["cmd"])
    assert outcome is not None and outcome["state"] == "cancelled"
    assert rig.cable.writes == 0


def test_host_activity_cannot_admit_an_observed_routine_without_supervision(tmp_path: Path) -> None:
    rig = routine_rig(tmp_path)
    grant = record("grant.json") | {"liveness": "observed"}
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    run, _ = approve(rig, steps=[{"do": "write", "target": LAMP, "args": {"for_ms": 100}}])
    rig.gateway.describe(AGENT, {})
    outcome: Any = rig.gateway.request(AGENT, run)
    assert outcome["refused"]["field"] == "liveness"
    rig.gateway.tick()
    assert rig.cable.writes == 0


@pytest.mark.anyio
async def test_mcp_runs_only_the_approved_installed_routine_bytes(tmp_path: Path) -> None:
    def open_rig() -> Opened:
        nonlocal rig
        rig = routine_rig(tmp_path, trusted_read=False)
        Rig.open.remove(rig)
        grant_digest = grant_build(rig)
        window = record("approval-window.json")
        rig.service.put_approval(window | {"subject_digest": grant_digest})
        return rig.gateway, rig.close

    rig: Rig
    local = Local(open_rig, {token_digest("owner-issued-test-token"): AGENT})

    def approve_pending() -> dict[str, str]:
        console, owner = owner_console(rig)
        pending = {item["kind"]: item for item in rig.service.pending()}
        assert {p["scope"] for p in pending.values()} == {"act", "build"}
        approved: dict[str, str] = {}
        for kind, item in pending.items():
            ident = item["id"]
            approved[kind] = str(
                console.approve(ident, owner.get(console.approval_options(ident)))["id"]
            )
        return approved

    def reset() -> None:
        for domain in list(rig.port.node.latched):
            rig.port.node.local_stop(domain, False)
        rig.drivers.health(THING)

    try:
        principal = await local.authenticate("owner-issued-test-token")
        assert principal == AGENT
        async with Client(build_server(local, principal), mode="legacy") as client:

            async def call(name: str, *, refused: bool = False, **args: Any) -> dict[str, Any]:
                reply = await client.call_tool(name, args)
                assert bool(reply.is_error) == refused and reply.structured_content, reply
                return dict(reply.structured_content)

            proposal = record("routine-propose-call.json")
            proposal["routine"]["steps"] = [
                {"do": "write", "target": LAMP, "args": {"for_ms": 150}},
                {"do": "wait", "ms": 800},
                {"do": "write", "target": LAMP, "args": {"for_ms": 150}},
            ]
            made = await call("nm_routine", **proposal)
            replay = await call("nm_routine", action="test", id=made["id"])
            assert replay["replay"]["passed"] and replay["replay"]["outputs_inhibited"]
            identity = made["digest"]
            staged = await call("nm_artifact", action="stage", kind="routine", source=identity)
            assert staged["artifact"]["digest"] == identity
            evaluated = await call("nm_artifact", action="evaluate", digest=identity)
            assert evaluated["evaluation"]["passed"]
            install: dict[str, Any] = {"action": "install", "digest": identity, "target": THING}
            waiting = await call(
                "nm_artifact", refused=True, **install, approval="approval:pending"
            )
            assert waiting["refused"]["field"] == "approval"
            approvals = await local.call(lambda _: approve_pending())
            stopped = await call("nm_request", action="stop", scope=f"{THING}/all", cmd="inhibit")
            assert stopped["latched"] is True
            installed = await call("nm_artifact", **install, approval=approvals["artifact"])
            assert installed["outputs_inhibited"]
            assert installed["artifact"]["digest"] == identity
            await local.call(lambda _: reset())

            proposal["routine"]["steps"][0]["args"]["for_ms"] = 160
            revised = await call("nm_routine", **proposal)
            assert revised["digest"] != identity
            run: dict[str, Any] = {
                "action": "run_routine",
                "routine": installed["artifact"]["id"],
                "digest": identity,
                "cmd": "mcp-run",
            }
            assert (await call("nm_request", **run))["state"] == "accepted"
            for _ in range(16):
                await local.call(lambda _: rig.advance(200))
                await call("nm_describe")
                await local.call(lambda core: core.tick())
            done = await call("nm_observe", mode="command", cmd=run["cmd"])
            assert done["command"]["state"] == "completed"
            duplicate = await call("nm_request", **run)
            assert duplicate["state"] == "completed" and duplicate["dup"] is True

            def tamper(core: Gateway) -> dict[str, Any]:
                blob = core.journal.last("artifact_blob", identity)
                assert blob is not None
                core.journal.append(
                    "artifact_blob", blob.body | {"data": "Y2hhbmdlZA=="}, key=identity
                )
                return blob.body

            exact = await local.call(tamper)
            changed = await call("nm_request", refused=True, **(run | {"cmd": "changed-bytes"}))
            assert changed["refused"]["reason"] == "stale_revision"
            await local.call(lambda core: core.journal.append("artifact_blob", exact, key=identity))
            await local.call(lambda _: rig.service.revoke("approvals", approvals["artifact"]))
            revoked = await call("nm_request", refused=True, **(run | {"cmd": "revoked-build"}))
            assert revoked["refused"]["reason"] == "stale_revision"
            assert await local.call(lambda _: rig.cable.writes) == 2
            count = await local.call(
                lambda _: rig.service.db.execute(
                    "SELECT COUNT(*), SUM(on_ms) FROM routine_charges"
                ).fetchone()
            )
            assert count == (2, 300)
    finally:
        local.close()


@pytest.mark.parametrize("first", ["stop", "observe", "retry"])
def test_first_operation_after_authority_loss_and_a_node_and_gateway_restart(
    tmp_path: Path, first: str
) -> None:
    rig = routine_rig(tmp_path, trusted_read=False)
    write = {"do": "write", "target": LAMP, "args": {"for_ms": 200}}
    run, _ = approve(rig, steps=[write, write])
    assert rig.gateway.request(AGENT, run)["state"] == "accepted"
    rig.gateway.tick()
    child = step_cmd(run["cmd"], 0)
    running = rig.gateway.executor.command(child)
    assert running is not None and running["state"] == "running"

    boot = rig.session.boot
    rig.port.reboot()
    rig.advance(BUDGET_REFILL_MS)
    rig.session.reconnect()
    assert rig.session.boot != boot and rig.port.plant.outputs["lamp"] is None
    rig.drivers.health(THING)
    gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall, monotonic=rig.wall)
    transport = rig.authority.transport
    offline = Offline()
    rig.authority.transport = offline
    observe = {"mode": "command", "cmd": run["cmd"]}
    stop = {"action": "stop", "scope": LAMP, "cmd": "after-loss"}
    head = rig.journal.head()
    try:
        if first == "stop":
            stopped = gateway.request(AGENT, stop)
            assert stopped["state"] == "safe" and stopped["latched"] is True
            assert "lamp" in rig.link.latched and offline.calls == []
        else:
            with pytest.raises(ConnectionError, match="authority is offline"):
                if first == "observe":
                    gateway.observe(READER, observe)
                else:
                    gateway.request(AGENT, run)
            assert offline.calls == ["seen"]
            assert rig.journal.head() == head
    finally:
        rig.authority.transport = transport

    # Verify the restored client's first retry before scheduling any work.
    if first == "retry":
        duplicate = gateway.request(AGENT, run)
        assert duplicate["dup"] is True and duplicate["state"] == "unknown"
    head = rig.journal.head()
    for command in (run["cmd"], child):
        found: Any = gateway.observe(READER, observe | {"cmd": command})["command"]
        assert found["state"] == "unknown" and "basis" not in found
    assert rig.journal.head() == head
    if first != "retry":
        duplicate = gateway.request(AGENT, run)
        assert duplicate["dup"] is True and duplicate["state"] == "unknown"
    if first != "stop":
        assert gateway.request(AGENT, stop)["latched"] is True
    rig.port.node.local_stop("lamp", False)
    rig.drivers.health(THING)
    rig.gateway = gateway
    assert rig.pulse("new-after-loss")["refused"]["reason"] == "fenced"
    gateway.tick()
    assert rig.cable.writes == 1 and rig.port.plant.outputs["lamp"] is None
    assert rig.service.db.execute("SELECT SUM(on_ms) FROM routine_charges").fetchone() == (200,)
