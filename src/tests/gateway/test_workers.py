"""Read a recorded camera through real stdio and an output adapter through its authority."""

import base64
import copy
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from neuromast.cli import main
from neuromast.contract.messages import Result
from neuromast.gateway.driver_host import Link, StdioSession, launch_plan, start
from neuromast.gateway.records import errors, record_digest
from neuromast.workers.camera import Frame, load_camera

from .rig import AGENT, FIXTURES, READER, Rig, fresh_index, record


def test_camera_returns_inferred_claims_and_principal_bound_expiring_evidence(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rig = Rig(tmp_path)
    thing = "urn:nm:thing:0123456789abcdef"
    frame = Frame(4, 3, b"dddddddddddd")
    (tmp_path / "empty.pgm").write_bytes(frame.pgm())
    frames = tmp_path / "frames"
    frames.mkdir()
    (frames / "one.pgm").write_bytes(frame.pgm())
    calibration = {
        "crop": [0, 0, 4, 3],
        "mask": [[0, 0, 3, 3]],
        "empty": "empty.pgm",
        "regions": {"left": [0, 0, 3, 3]},
        "min_cov": 0.8,
        "delta": 30,
        "ttl_s": 2,
        "purpose": "Tray inventory",
        "indicator": True,
    }
    (tmp_path / "cal.json").write_text(json.dumps(calibration))
    values = {"camera": "", "frames": "frames", "calibration": "cal.json"}
    config = tmp_path / "manual.json"
    config.write_text(json.dumps({"thing": thing, "launched_by": "driver_host", "config": values}))
    target = shlex.join((sys.executable, "-m", "neuromast.workers.camera", "--config", str(config)))
    assert main(["doctor", "--target", "stdio:" + target]) == 0
    assert f"Camera {thing} Calibrated tray camera / tray_frame: ready" in capsys.readouterr().err
    camera = load_camera(config)
    description = camera.install.installed
    camera.source.close()
    subject = description["properties"]["tray"]["nm:site"]["subject"]
    owner_grant = record("grant.json")
    camera_terms = {
        "inputs": [f"{thing}/tray_frame", f"{thing}/tray"],
        "evidence_policy_max": "crop",
        "evidence_max_bytes": 100,
        "camera": {
            "regions": ["left"],
            "classes": ["empty", "occupied"],
            "retention_s": 2,
            "indicator": True,
        },
    }
    grant = owner_grant | {
        "scopes": [*owner_grant["scopes"], "evidence"],
        "subjects": [subject],
        "attention": owner_grant["attention"] | camera_terms,
    }
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    reader = grant | {"id": "grant:second", "principal": READER, "effects": []}
    rig.service.put_grant(reader | {"digest": record_digest(reader)})
    driver: dict[str, Any] = json.loads((FIXTURES / "nm-sim-tray.driver.json").read_text())
    driver["entry"] = [sys.executable, "-m", "neuromast.workers.camera"]
    driver["config"] = {key: {"type": "string", "about": key} for key in values}
    port = start(launch_plan(driver, thing, values, {}, {}, False, None), tmp_path, "driver_host")
    try:
        session = StdioSession(port)
        session.hello(thing)
        rig.drivers.attach(description, session, simulated=True)
        rig.gateway.tick()
        snapshot: Any = rig.gateway.observe(AGENT, {"mode": "snapshot", "subject": subject})
        assert not errors(snapshot, "tools/nm_observe.result.json")
        by_name = {item["fact"]: item for item in snapshot["facts"]}
        assert by_name["tray"]["kind"] == "inferred"
        assert by_name["tray"]["value"]["items"][0]["cls"] == "empty"
        handle = by_name["tray_frame"]["value"]["handle"]
        assert handle.startswith("evd:")
        evidence: Any = rig.gateway.evidence(AGENT, {"handle": handle})
        assert not errors(evidence, "tools/nm_evidence.result.json")
        assert base64.b64decode(evidence["b64"]) == camera.cal.masked(frame).pgm()
        assert "refused" in rig.gateway.evidence(READER, {"handle": handle})
        rig.service.revoke("grants", str(grant["id"]))
        assert "refused" in rig.gateway.evidence(AGENT, {"handle": handle})
        rig.service.set_console_grant(
            grant | {"revision": owner_grant["revision"] + 1, "digest": record_digest(grant)}
        )
        rig.advance(2500)
        assert "refused" in rig.gateway.evidence(AGENT, {"handle": handle})
        # Moving the clock back inside the lifetime cannot restore an old
        # handle. Refuse locally before asking the worker for any bytes.
        rig.wall.ms -= 1500
        with patch.object(rig.gateway.evidence_store, "fetch") as fetch:
            assert "refused" in rig.gateway.evidence(AGENT, {"handle": handle})
            fetch.assert_not_called()
    finally:
        port.close()


def test_authority_relays_reads_and_rejects_raw_effects_on_an_adapter(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    name = "nm-sim-spectro"
    driver: dict[str, Any] = json.loads((FIXTURES / f"{name}.driver.json").read_text())
    driver["entry"] = [sys.executable, "-m", "neuromast.adapters.nm_sim_spectro"]
    description: dict[str, Any] = json.loads((FIXTURES / f"{name}.installed.json").read_text())
    thing = str(description["id"])
    target = f"{thing}/acquire"
    plan = launch_plan(
        driver, thing, {"port": "simulated"}, {}, {"acquire": ["start", "cancel"]}, True, None
    )
    rig.service.put_thing(description)
    with pytest.raises(PermissionError, match="own unprivileged account"):
        rig.service.start_adapter(plan, tmp_path, gateway_uid=os.getuid())
    rig.service.start_adapter(
        plan,
        tmp_path,
        gateway_uid=os.getuid(),
        simulated=True,
        programs={"acquire": ["profile-a"]},
        index=fresh_index(plan),
    )
    session = rig.authority.adapter(thing)
    link = rig.drivers.attach(description, session, simulated=session.simulated)
    assert isinstance(session.call("read", {"refs": list(description["properties"])}), Result)
    assert session.call("challenge", {"ref": "acquire", "cmd": "raw", "ttl_ms": 100}) is None
    assert session.call("write", {"ref": "acquire", "cmd": "raw"}) is None
    effect = {
        "target": target,
        "budget_key": description["actions"]["acquire"]["nm:site"]["budget_key"],
        "class_max": "damaging",
        "holds": False,
        "max_starts_per_day": 10,
        "max_total": {"on_ms_per_day": 1000},
    }
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"].append(effect)
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, target)
    rig.gateway.executor.monotonic = rig.wall  # the authority checks deadlines on this clock
    asked = {
        "action": "request",
        "target": target,
        "cmd": "adapter-1",
        "expect_rev": link.rev,
        "expect_boot": session.boot,
        "expires_ms": 5000,
        "args": {"op": "start", "program": "x"},
    }
    denied: Any = rig.gateway.request(AGENT, asked)
    assert denied["refused"]["field"] == "program"
    accepted: Any = rig.gateway.request(
        AGENT,
        asked
        | {
            "cmd": "adapter-2",
            "args": {"op": "start", "program": "profile-a"},
        },
    )
    assert accepted.get("state") == "unknown", accepted
    next_start: Any = rig.gateway.request(
        AGENT,
        asked
        | {"cmd": "adapter-3", "args": {"op": "start", "program": "profile-a"}}
        | {"expect_rev": link.rev},  # health was read again after the uncertain start
    )
    assert next_start["refused"]["reason"] == "fenced"
    assert rig.service.db.execute("SELECT COUNT(*) FROM tally").fetchone()[0] == 1


def spectro(rig: Rig, tmp_path: Path) -> tuple[Link, dict[str, Any]]:
    """nm-sim-spectro started by the authority and granted, with a person present; its link and
    a start request. The executor's deadline clock is the authority's, as on one machine."""
    name = "nm-sim-spectro"
    driver: dict[str, Any] = json.loads((FIXTURES / f"{name}.driver.json").read_text())
    driver["entry"] = [sys.executable, "-m", "neuromast.adapters.nm_sim_spectro"]
    description: dict[str, Any] = json.loads((FIXTURES / f"{name}.installed.json").read_text())
    thing = str(description["id"])
    target = f"{thing}/acquire"
    qualified = {"acquire": ["start", "cancel"]}
    plan = launch_plan(driver, thing, {"port": "simulated"}, {}, qualified, True, None)
    rig.service.put_thing(description)
    programs = {"acquire": ["profile-a"]}
    rig.service.start_adapter(
        plan,
        tmp_path,
        gateway_uid=os.getuid(),
        simulated=True,
        programs=programs,
        index=fresh_index(plan),
    )
    session = rig.authority.adapter(thing)
    link = rig.drivers.attach(description, session, simulated=session.simulated)
    budget = description["actions"]["acquire"]["nm:site"]["budget_key"]
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    grant["effects"].append(
        {
            "target": target,
            "budget_key": budget,
            "class_max": "damaging",
            "holds": False,
            "max_starts_per_day": 10,
            "max_total": {"on_ms_per_day": 1000},
        }
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, target)
    rig.gateway.executor.monotonic = rig.wall
    asked = {
        "action": "request",
        "target": target,
        "cmd": "start-1",
        "expect_rev": link.rev,
        "expect_boot": session.boot,
        "expires_ms": 5000,
        "args": {"op": "start", "program": "profile-a"},
    }
    return link, asked


def test_a_qualified_cancel_towards_safe_is_never_fenced_by_an_unknown_start(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    link, asked = spectro(rig, tmp_path)
    assert rig.gateway.request(AGENT, asked)["state"] == "unknown"
    again: Any = rig.gateway.request(AGENT, asked | {"cmd": "start-2", "expect_rev": link.rev})
    assert again["refused"]["reason"] == "fenced"
    cancel = asked | {"cmd": "cancel-1", "expect_rev": link.rev}
    reached: Any = rig.gateway.request(AGENT, cancel | {"args": {"op": "cancel", "of": "start-1"}})
    assert reached["refused"]["reason"] == "prereq"  # past the fence: no run there to cancel
    assert reached["refused"]["enforcer"] in ("adapter", "instrument")


def test_a_cancel_towards_safe_only_if_a_fresh_reading_says_so_is_fenced_otherwise(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    link, asked = spectro(rig, tmp_path)
    assert rig.gateway.request(AGENT, asked)["state"] == "unknown"
    link.description = copy.deepcopy(link.description)
    site = link.description["actions"]["acquire"]["nm:site"]
    when: dict[str, Any] = {"ref": "run_state", "op": "eq", "value": "IDLE"}
    site["direction"]["cancel"] = {"towards_if": [when]}
    cancel = asked | {"args": {"op": "cancel", "of": "start-1"}}

    def ask(cmd: str) -> Any:
        return rig.gateway.request(AGENT, cancel | {"cmd": cmd, "expect_rev": link.rev})

    assert ask("cancel-1")["refused"]["reason"] == "fenced"  # no reading yet
    rig.gateway.tick()  # a fresh measured run_state: IDLE
    when["value"] = "ACQUIRING"
    assert ask("cancel-2")["refused"]["reason"] == "fenced"
    when["value"] = 1
    assert ask("cancel-3")["refused"]["reason"] == "fenced"  # a number never equals a string
    when["value"] = "IDLE"
    assert ask("cancel-4")["refused"]["enforcer"] in ("adapter", "instrument")


def test_a_cancel_towards_safe_is_fenced_when_its_fact_is_stale_or_not_measured(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    link, asked = spectro(rig, tmp_path)
    assert rig.gateway.request(AGENT, asked)["state"] == "unknown"
    link.description = copy.deepcopy(link.description)
    site = link.description["actions"]["acquire"]["nm:site"]
    when: dict[str, Any] = {"ref": "run_state", "op": "eq", "value": "IDLE"}
    site["direction"]["cancel"] = {"towards_if": [when]}
    cancel = asked | {"args": {"op": "cancel", "of": "start-1"}}
    rig.gateway.tick()  # a fresh measured run_state: IDLE
    executor = rig.gateway.executor
    latest = executor.facts
    fresh = latest(f"{link.description['id']}/run_state")
    assert fresh is not None
    assert (fresh["kind"], fresh["state"], fresh["value"]) == ("measured", "fresh", "IDLE")

    def ask(cmd: str, **changed: Any) -> Any:
        def facts(ref: str) -> Any:
            fact = latest(ref)
            return None if fact is None else fact | changed

        executor.facts = facts
        return rig.gateway.request(AGENT, cancel | {"cmd": cmd, "expect_rev": link.rev})

    assert ask("cancel-1", state="stale")["refused"]["reason"] == "fenced"
    assert ask("cancel-2", kind="inferred")["refused"]["reason"] == "fenced"
    assert ask("cancel-3")["refused"]["enforcer"] in ("adapter", "instrument")


def test_a_request_that_expires_after_its_checks_never_reaches_the_adapter(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    _, asked = spectro(rig, tmp_path)
    append = rig.journal.append

    def slow(kind: str, body: Any, key: str | None = None) -> Any:
        if kind == "command":
            rig.wall.ms += 6000  # journalling the reservation outlasts the request's expires_ms
        return append(kind, body, key)

    sent: list[Any] = []
    execute = rig.authority.adapter_execute

    def counted(request: Any) -> Any:
        sent.append(request)
        return execute(request)

    rig.journal.append = slow  # type: ignore[method-assign]
    rig.authority.adapter_execute = counted  # type: ignore[method-assign]
    late: Any = rig.gateway.request(AGENT, asked)
    assert (late["refused"]["reason"], late["refused"]["field"]) == ("expired", "expires_ms")
    assert sent == []
    entry = rig.journal.last("receipt", "start-1")
    assert entry is not None and entry.body["reservation"]["state"] == "released"
    rig.journal.append = append  # type: ignore[method-assign]
    passed: Any = rig.gateway.request(AGENT, asked | {"cmd": "start-2"})
    assert passed["state"] == "unknown" and sent[0]["deadline_ms"] == rig.wall.ms + 5000
