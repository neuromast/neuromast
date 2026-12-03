"""The digest lifecycle, software authenticator and health gate against nm-sim."""

import base64
import json
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.canonical import Json, digest
from neuromast.contract.messages import Result
from neuromast.gateway.console import Console, Refused
from neuromast.gateway.gateway import Gateway, ScopeError
from neuromast.gateway.records import errors, record_bytes, record_digest
from neuromast.sim.artifacts import DATASET, FACT, report_digest

from ..support import THING
from .rig import AGENT, READER, Rig, record
from .test_console import Authenticator

BASELINE = "sim-soil-baseline@1"
ALTERNATE = "sim-soil-alternate@1"
FIRMWARE = "sim-plant-firmware@1"
MODEL_FACT = f"basil/{FACT}"


def grant_build(rig: Rig, name: str = "grant.json") -> str:
    grant = record(name)
    grant["scopes"].append("build")
    identity = record_digest(grant)
    rig.service.put_grant(grant | {"digest": identity})
    return identity


def call(rig: Rig, action: str, *, principal: str = AGENT, **args: Any) -> Any:
    result = rig.gateway.artifact(principal, {"action": action, **args})
    assert not errors(result, "tools/nm_artifact.result.json"), result
    return result


def stage(rig: Rig, source: str = BASELINE, kind: str = "model") -> str:
    return str(call(rig, "stage", source=source, kind=kind)["artifact"]["digest"])


def install(rig: Rig, identity: str, approval: str = "approval:pending", **args: Any) -> Any:
    params = {"digest": identity, "approval": approval, "target": THING} | args
    return call(rig, "install", **params)


def owner_console(rig: Rig) -> tuple[Console, Authenticator]:
    console = Console(rig.service, 8765, setup_code="owner-code")
    owner = Authenticator(console.origin)
    console.register("owner-code", owner.create(console.registration_options("owner-code")))
    return console, owner


def approve(rig: Rig, identity: str, console: Console, owner: Authenticator) -> str:
    assert install(rig, identity)["refused"]["field"] == "approval"
    pending = next(
        p["id"]
        for p in rig.service.pending()
        if p["kind"] == "artifact" and p["subject_digest"] == identity and p["principal"] == AGENT
    )
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    assert approval["subject_digest"] == identity and approval["target"] == THING
    return str(approval["id"])


def evaluated(rig: Rig, name: str = BASELINE) -> str:
    identity = stage(rig, name)
    assert call(rig, "evaluate", digest=identity, dataset=DATASET)["evaluation"]["passed"]
    return identity


def tick(rig: Rig) -> None:
    rig.advance(1000)
    rig.gateway.tick()


def test_artifacts_are_content_addressed_idempotent_and_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)

    def network(*args: object, **kwargs: object) -> None:
        pytest.fail("the offline evaluator opened a socket")

    monkeypatch.setattr(socket, "socket", network)
    identity = stage(rig)
    assert stage(rig, identity) == identity
    (entry,) = rig.journal.entries(kinds=("artifact_blob",))
    exact = base64.b64decode(entry.body["data"])
    staged = call(rig, "status", digest=identity)["artifact"]
    assert staged["digest"] == digest(exact) and staged["bytes"] == len(exact)
    assert staged["state"] == "staged" and staged["evaluated"]["mode"] == "simulated"
    assert install(rig, identity)["refused"]["field"] == "evaluation"
    first = call(rig, "evaluate", digest=identity)
    assert call(rig, "evaluate", digest=identity, dataset=DATASET) == first
    assert first["where"] == "console" and first["artifact"]["state"] == "evaluated"
    assert first["evaluation"] == {
        "dataset": DATASET,
        "network_off": True,
        "misses": 0,
        "false_alarms": 0,
        "baseline_won": False,
        "passed": True,
        "report": staged["evaluated"]["report"],
    }
    assert rig.service.pending() == [] and rig.cable.writes == 0


@pytest.mark.parametrize(
    ("name", "misses", "false_alarms"),
    [
        ("sim-soil-regression@1", 1, 0),
        ("sim-soil-sensitive@1", 0, 1),
    ],
)
def test_failed_replays_record_errors_and_cannot_be_approved(
    tmp_path: Path, name: str, misses: int, false_alarms: int
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = stage(rig, name)
    evaluated_result = call(rig, "evaluate", digest=identity)
    report = evaluated_result["evaluation"]
    assert (report["misses"], report["false_alarms"]) == (misses, false_alarms)
    assert report["baseline_won"] is True and report["passed"] is False
    assert "where" not in evaluated_result
    assert install(rig, identity)["refused"]["field"] == "evaluation"
    assert rig.service.pending() == [] and rig.cable.writes == 0


def test_console_approval_is_required_and_bound_to_digest_target_and_principal(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = evaluated(rig)
    other = evaluated(rig, ALTERNATE)
    console, owner = owner_console(rig)
    assert install(rig, identity, target="unknown")["refused"]["field"] == "target"
    assert install(rig, identity)["refused"]["field"] == "approval"
    assert install(rig, identity)["refused"]["field"] == "approval"
    (waiting,) = rig.service.pending()
    assert identity in console.page() and "0 misses and 0 false alarms" in console.page()
    options = console.approval_options(waiting["id"])
    with pytest.raises(Refused):
        console.approve(waiting["id"], owner.get(options, verified=False))
    assert rig.service.handle({"op": "approve"}) == {"error": "unknown op: 'approve'"}
    approval = approve(rig, identity, console, owner)
    assert call(rig, "status", digest=identity)["artifact"]["approval"] == approval
    assert install(rig, other, approval)["refused"]["field"] == "approval"
    with pytest.raises(ScopeError):
        install(rig, identity, approval, principal=READER)
    grant_build(rig, "grant-reader.json")
    assert install(rig, identity, approval, principal=READER)["refused"]["field"] == "approval"

    rig.link.simulated = False
    assert install(rig, identity, approval)["refused"]["field"] == "target"
    rig.link.simulated = True
    rig.port.node.local_stop("all", True)
    first = install(rig, identity, approval)
    assert first["outputs_inhibited"] is True and first["shadow"] is True
    assert install(rig, identity, approval) == first
    assert rig.journal.count("artifact_slot") == 1
    assert rig.gateway.state.latest(MODEL_FACT) is None
    assert rig.cable.writes == 0


def test_install_refuses_while_a_lamp_pulse_is_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    pulse = rig.pulse("running-during-install")
    assert pulse.get("state") == "running", pulse
    grant_build(rig)
    identity = evaluated(rig)
    approval = approve(rig, identity, *owner_console(rig))
    energized = rig.port.plant.outputs["lamp"]
    assert energized == {"for_ms": 400}

    result = install(rig, identity, approval)
    assert result["refused"]["field"] == "outputs_inhibited"
    assert "outputs_inhibited" not in result
    assert rig.journal.count("artifact_slot") == 0
    assert rig.port.plant.outputs["lamp"] == energized and rig.cable.writes == 1


def test_install_rechecks_every_stop_domain_after_local_reset(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = evaluated(rig)
    approval = approve(rig, identity, *owner_console(rig))
    rig.port.node.local_stop("all", True)
    rig.drivers.health(THING)
    rig.port.node.local_stop("oled", False)
    assert "oled" in rig.link.latched and "oled" not in rig.port.node.latched

    result = install(rig, identity, approval)
    assert result["refused"]["field"] == "outputs_inhibited"
    assert rig.journal.count("artifact_slot") == 0
    rig.port.node.local_stop("oled", True)
    assert install(rig, identity, approval)["outputs_inhibited"] is True
    rig.port.node.local_stop("oled", False)
    assert install(rig, identity, approval)["refused"]["field"] == "outputs_inhibited"
    assert rig.journal.count("artifact_slot") == 1 and rig.cable.writes == 0


@pytest.mark.parametrize("problem", ["lost", "other_boot", "malformed"])
def test_install_requires_valid_health_for_the_current_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = evaluated(rig)
    approval = approve(rig, identity, *owner_console(rig))
    rig.port.node.local_stop("all", True)
    health = rig.drivers.health(THING)
    assert isinstance(health, Result)
    if problem == "lost":
        rig.cable.lose.add("health")
    else:
        evidence = dict(health.result)
        if problem == "other_boot":
            evidence["boot"] = "previous-boot"
        else:
            del evidence["leases"]

        def faulty_health(method: str, params: Mapping[str, object]) -> Result:
            assert method == "health" and not params
            return Result(health.id, evidence)

        monkeypatch.setattr(rig.session, "call", faulty_health)

    assert install(rig, identity, approval)["refused"]["field"] == "health"
    assert rig.journal.count("artifact_slot") == 0 and rig.cable.writes == 0


def test_install_reports_a_retry_delay_while_another_model_is_in_shadow(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    base = evaluated(rig)
    alternate = evaluated(rig, ALTERNATE)
    base_approval = approve(rig, base, console, owner)
    alternate_approval = approve(rig, alternate, console, owner)
    rig.port.node.local_stop("all", True)
    assert install(rig, base, base_approval)["shadow"]

    refused = install(rig, alternate, alternate_approval)["refused"]
    assert refused["reason"] == "busy" and refused["retry"] == "later"
    assert refused["retry_after_ms"] > 0
    assert rig.journal.count("artifact_slot") == 1
    tick(rig)
    tick(rig)
    assert install(rig, alternate, alternate_approval)["shadow"]


def test_model_cutover_waits_for_inhibition_and_keeps_the_incumbent(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_digest = grant_build(rig)
    rig.service.put_approval(record("approval-window.json") | {"subject_digest": grant_digest})
    console, owner = owner_console(rig)
    base = evaluated(rig)
    alternate = evaluated(rig, ALTERNATE)
    base_approval = approve(rig, base, console, owner)
    alternate_approval = approve(rig, alternate, console, owner)
    rig.port.node.local_stop("all", True)
    assert install(rig, base, base_approval)["shadow"]
    tick(rig)
    tick(rig)
    assert install(rig, alternate, alternate_approval)["shadow"]
    rig.port.plant.soil = 27200
    tick(rig)
    key = f"{THING}/model"
    checked = rig.journal.last("artifact_slot", key)
    assert checked is not None and checked.body["phase"] == "checked"
    before = rig.gateway.state.latest(MODEL_FACT)
    assert before is not None and before["producer"] == f"model:{base}"
    assert before["value"] is True

    rig.port.node.local_stop("lamp", False)
    rig.drivers.health(THING)
    rig.advance(1000)
    rig.port.plant.soil = 16000
    pulse = rig.pulse("running-during-cutover")
    assert pulse.get("state") == "running", pulse
    rig.gateway.tick()
    assert rig.port.plant.outputs["lamp"] == {"for_ms": 400}
    assert rig.journal.last("artifact_slot", key) == checked
    incumbent = rig.gateway.state.latest(MODEL_FACT)
    assert incumbent is not None and incumbent["producer"] == f"model:{base}"
    assert incumbent["state"] == "fresh" and incumbent["value"] is False

    tick(rig)  # A finished pulse still leaves the lamp domain unlatched.
    assert rig.journal.last("artifact_slot", key) == checked
    rig.port.node.local_stop("lamp", True)
    rig.cable.lose.add("health")
    tick(rig)
    assert rig.journal.last("artifact_slot", key) == checked
    incumbent = rig.gateway.state.latest(MODEL_FACT)
    assert incumbent is not None and incumbent["producer"] == f"model:{base}"
    rig.cable.lose.clear()
    tick(rig)
    active = rig.journal.last("artifact_slot", key)
    assert active is not None and active.body["phase"] == "active"
    assert active.body["digest"] == alternate
    fact = rig.gateway.state.latest(MODEL_FACT)
    assert fact is not None and fact["state"] == "fresh"
    assert fact["producer"] == f"model:{alternate}" and rig.cable.writes == 1


@pytest.mark.parametrize("substitution", ["payload", "evaluation", "target", "metadata_only"])
def test_authority_rejects_substituted_artifact_approval_inputs(
    tmp_path: Path, substitution: str
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = stage(rig)
    result = call(rig, "evaluate", digest=identity)
    blob = rig.journal.last("artifact_blob", identity)
    assert blob is not None
    artifact = result["artifact"] | {"target": THING}
    evaluation = result["evaluation"]
    message = {
        "op": "ask",
        "kind": "artifact",
        "scope": "build",
        "principal": AGENT,
        "target": THING,
        "record": artifact,
        "evaluation": evaluation,
        "data": blob.body["data"],
    }
    if substitution == "payload":
        other = rig.journal.last("artifact_blob", stage(rig, ALTERNATE))
        assert other is not None
        message["data"] = other.body["data"]
    elif substitution == "evaluation":
        evaluation["misses"] = 1
        evaluation["report"] = report_digest(identity, evaluation)
        artifact["evaluated"]["report"] = evaluation["report"]
    elif substitution == "target":
        message["target"] = artifact["target"] = "unregistered-simulator"
    else:
        del message["data"]
        del message["evaluation"]
    with pytest.raises(ValueError):
        rig.service.handle(message)
    assert rig.service.pending() == [] and rig.cable.writes == 0


def test_console_ignores_legacy_artifact_pending_without_verified_bytes(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    identity = stage(rig)
    result = call(rig, "evaluate", digest=identity)
    artifact = result["artifact"] | {"target": THING}
    pending = "pending:legacy-artifact"
    body = {
        "id": pending,
        "kind": "artifact",
        "scope": "build",
        "principal": AGENT,
        "target": THING,
        "subject_digest": identity,
        "record": artifact,
        "evaluation": result["evaluation"],
    }
    rig.service.db.execute("INSERT INTO pending VALUES (?, ?)", (pending, json.dumps(body)))
    console, _ = owner_console(rig)
    with pytest.raises(Refused):
        console.approval_options(pending)
    legacy = console.draft(body)
    rig.service.db.execute(
        "INSERT INTO approvals VALUES (?, ?)", (legacy["id"], json.dumps(legacy))
    )
    assert identity not in console.page() and rig.authority.approvals() == [
        record("approval-window.json")
    ]
    assert install(rig, identity, legacy["id"])["refused"]["field"] == "approval"


def test_authority_rejects_forged_pass_for_an_out_of_bounds_routine(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    routine = record("routine-propose-call.json")["routine"] | {"revision": 1, "state": "tested"}
    routine["steps"][1]["args"]["for_ms"] = 501
    data = record_bytes(routine)
    routine["digest"] = identity = digest(data)
    report: dict[str, Json] = {"passed": True, "network_off": True}
    report["report"] = report_digest(identity, report)
    artifact = {
        "id": "artifact:three-blinks",
        "kind": "routine",
        "state": "evaluated",
        "bytes": len(data),
        "media": "application/json",
        "digest": identity,
        "source": AGENT,
        "target": THING,
        "provenance": "provenanced",
        "routine": routine,
        "evaluated": {
            "mode": "simulated",
            "suite": "sim-routine-check",
            "report": report["report"],
        },
    }
    with pytest.raises(ValueError, match="artifact evaluation does not match"):
        rig.authority.ask(
            "artifact",
            "build",
            AGENT,
            THING,
            artifact,
            evaluation=report,
            data=base64.b64encode(data).decode(),
        )
    assert rig.service.pending() == [] and rig.cable.writes == 0


def test_console_rechecks_live_build_grant_after_challenge(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    identity = evaluated(rig)
    assert install(rig, identity)["refused"]["field"] == "approval"
    (pending,) = rig.service.pending()
    challenge = console.approval_options(pending["id"])
    rig.service.revoke("grants", record("grant.json")["id"])
    with pytest.raises(Refused):
        console.approve(pending["id"], owner.get(challenge))
    assert all(a["kind"] != "artifact" for a in rig.authority.approvals())


def test_fresh_approval_can_reinstall_a_failed_digest_but_retries_cannot(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    identity = evaluated(rig)
    first = approve(rig, identity, console, owner)
    rig.port.node.local_stop("all", True)
    assert install(rig, identity, first)["shadow"]
    rig.port.plant.soil = None
    tick(rig)
    rig.port.plant.soil = 29000
    before = rig.journal.count("artifact_slot")
    assert install(rig, identity, first)["shadow"] is False
    assert rig.journal.count("artifact_slot") == before
    rig.service.revoke("approvals", first)
    second = approve(rig, identity, console, owner)
    assert second != first
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    installed_again = install(rig, identity, second)
    assert installed_again["shadow"] and installed_again["artifact"]["state"] == "installed"
    assert install(rig, identity, second) == installed_again
    assert rig.journal.count("artifact_slot") == before + 1
    tick(rig)
    tick(rig)
    fact = rig.gateway.state.latest(MODEL_FACT)
    assert fact is not None and fact["state"] == "fresh" and fact["producer"] == f"model:{identity}"
    assert rig.cable.writes == 0


def test_unregistered_content_and_datasets_are_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    assert call(rig, "stage", kind="model", source="https://example.invalid")["refused"] == {
        "reason": "unsupported",
        "field": "source",
        "enforcer": "gateway",
        "retry": "never",
    }
    assert call(rig, "stage", kind="firmware", source=BASELINE)["refused"]["field"] == "source"
    assert call(rig, "status", digest=digest(b"missing"))["refused"]["field"] == "digest"
    identity = stage(rig)
    assert call(rig, "evaluate", digest=identity, dataset="/tmp/file")["refused"]["field"] == (
        "dataset"
    )
    assert rig.journal.count("artifact_eval") == 0


def test_firmware_and_routine_use_inert_install_slots(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    firmware = stage(rig, FIRMWARE, "firmware")
    assert call(rig, "evaluate", digest=firmware)["evaluation"]["passed"]
    fw_approval = approve(rig, firmware, console, owner)

    made: Any = rig.gateway.routine(AGENT, record("routine-propose-call.json"))
    routine = stage(rig, str(made["digest"]), "routine")
    assert routine == digest(record_bytes(made["routine"]))
    stored = call(rig, "status", digest=routine)["artifact"]
    assert stored["id"] == "artifact:three-blinks" and stored["routine"]["digest"] == routine
    assert call(rig, "evaluate", digest=routine)["refused"]["field"] == "routine"
    with pytest.raises(ScopeError):
        call(rig, "status", principal=READER, digest=routine)
    grant_build(rig, "grant-reader.json")
    assert call(rig, "status", principal=READER, digest=routine)["refused"]["field"] == "digest"

    rig.gateway.tick()
    replay: Any = rig.gateway.routine(AGENT, {"action": "test", "id": made["id"]})
    assert replay["replay"]["passed"]
    assert call(rig, "evaluate", digest=routine)["evaluation"]["passed"]
    routine_approval = approve(rig, routine, console, owner)
    rig.port.node.local_stop("all", True)
    revision = rig.port.node.rev
    assert install(rig, firmware, fw_approval)["outputs_inhibited"] is True
    assert install(rig, routine, routine_approval)["outputs_inhibited"]
    assert rig.port.node.rev == revision
    assert not any(a["kind"] == "routine" for a in rig.authority.approvals())
    assert rig.cable.writes == 0


@pytest.mark.parametrize("revoke_fallback", [False, True])
def test_failed_shadow_blinds_dependents_and_rolls_back_only_to_live_approval(
    tmp_path: Path, revoke_fallback: bool
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    baseline = evaluated(rig)
    baseline_approval = approve(rig, baseline, console, owner)
    rig.port.node.local_stop("all", True)
    assert install(rig, baseline, baseline_approval)["shadow"]
    tick(rig)
    assert rig.gateway.state.latest(MODEL_FACT) is None
    tick(rig)
    fact = rig.gateway.state.latest(MODEL_FACT)
    assert fact is not None and fact["producer"] == f"model:{baseline}" and fact.get("simulated")
    assert fact["state"] == "fresh" and fact["kind"] == "inferred"

    # Keep a direct rule and a builder-derived rule, as if replayed and approved previously.
    objective = record("objective.json") | {
        "maintain": [{"builder": "last@1", "fact": "derived_alert", "params": {"of": MODEL_FACT}}],
        "state": "active",
    }
    rig.journal.append("objective", objective, key=str(objective["id"]))
    for name, ref, producer in (
        ("direct", MODEL_FACT, f"model:{baseline}"),
        ("derived", "basil/derived_alert", f"builder:last@1#model:{baseline}"),
    ):
        rule = record("rule-notify.json")
        rule["id"], rule["state"] = f"rule:{name}", "armed"
        rule["inputs"][0] |= {"ref": ref, "producer": producer, "kind": "inferred"}
        rig.journal.append("rule", rule, key=rule["id"])
    tick(rig)
    alternate = evaluated(rig, ALTERNATE)
    alternate_approval = approve(rig, alternate, console, owner)
    assert install(rig, alternate, alternate_approval)["shadow"]
    assert install(rig, baseline, baseline_approval)["shadow"] is False  # a historical retry
    if revoke_fallback:
        rig.service.revoke("approvals", baseline_approval)
    rig.port.plant.soil = None
    tick(rig)
    for ref in (MODEL_FACT, "basil/derived_alert"):
        blind = rig.gateway.state.latest(ref)
        assert blind is not None
        assert (blind["state"], blind["value"], blind.get("why")) == ("blind", None, "model_health")
        assert not errors(blind, "fact.schema.json")
    for name in ("direct", "derived"):
        suspended = rig.journal.last("rule", f"rule:{name}")
        assert suspended and suspended.body["state"] == "suspended"

    # Replace the gateway projection to check that the failure and rollback survive a restart.
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.port.plant.soil = 29000
    for _ in range(3):
        tick(rig)
    current = rig.gateway.state.latest(MODEL_FACT)
    assert current is not None and current["producer"] == f"model:{baseline}"
    assert current["state"] == ("blind" if revoke_fallback else "fresh")
    assert rig.journal.verify() and rig.cable.writes == 0


def test_expired_or_revoked_approval_never_installs_and_revocation_blinds_a_running_model(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    baseline = evaluated(rig)
    approval = approve(rig, baseline, console, owner)
    rig.port.node.local_stop("all", True)
    assert install(rig, baseline, approval)["shadow"]
    tick(rig)
    tick(rig)
    rig.service.revoke("approvals", approval)
    tick(rig)
    fact = rig.gateway.state.latest(MODEL_FACT)
    assert fact is not None and fact["state"] == "blind"
    assert install(rig, baseline, approval)["refused"]["field"] == "approval"

    alternate = evaluated(rig, ALTERNATE)
    expires = approve(rig, alternate, console, owner)
    rig.advance(31 * 86_400_000)
    assert install(rig, alternate, expires)["refused"]["field"] == "approval"
    assert rig.cable.writes == 0


def test_a_healthy_shadow_leaves_the_incumbent_visible_until_cutover(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    grant_build(rig)
    console, owner = owner_console(rig)
    base = evaluated(rig)
    rig.port.node.local_stop("all", True)
    assert install(rig, base, approve(rig, base, console, owner))["shadow"]
    tick(rig)
    tick(rig)

    alternate = evaluated(rig, ALTERNATE)
    approval = approve(rig, alternate, console, owner)
    assert install(rig, alternate, approval)["shadow"]
    rig.port.plant.soil = 27200
    tick(rig)
    incumbent = rig.gateway.state.latest(MODEL_FACT)
    assert incumbent is not None and incumbent["producer"] == f"model:{base}"
    assert incumbent["value"] is True and install(rig, alternate, approval)["shadow"]
    tick(rig)
    active = rig.gateway.state.latest(MODEL_FACT)
    assert active is not None and active["producer"] == f"model:{alternate}"
    assert active["value"] is False and not install(rig, alternate, approval)["shadow"]

    # A lost read immediately closes the gate, even while the cached raw sample is fresh.
    rig.cable.lose.add("read")
    tick(rig)
    blind = rig.gateway.state.latest(MODEL_FACT)
    assert blind is not None and blind["state"] == "blind"
    rig.cable.lose.clear()
    rig.port.node.local_stop("oled", False)
    before = rig.journal.count("artifact_slot")
    tick(rig)
    assert rig.journal.count("artifact_slot") == before
    assert rig.gateway.state.latest(MODEL_FACT) == blind
    rig.port.node.local_stop("oled", True)
    for _ in range(3):
        tick(rig)
    fallback = rig.gateway.state.latest(MODEL_FACT)
    assert fallback is not None and fallback["producer"] == f"model:{base}"
    assert fallback["state"] == "fresh" and rig.cable.writes == 0
