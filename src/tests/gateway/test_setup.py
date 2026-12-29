"""Commissioning through nm_setup against the simulated plant."""

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.driver_host import PinConnection
from neuromast.gateway.gateway import Gateway, ScopeError
from neuromast.gateway.records import errors
from neuromast.wiring import SIM_WIRING

from ..support import THING
from .rig import AGENT, READER, SOIL, Rig, record, rehearse
from .test_objectives import acting_proposal
from .test_state import basil


def setup(rig: Rig, action: str, **kwargs: object) -> dict[str, Any]:
    params = {"action": action, **kwargs}
    assert errors(params, "tools/nm_setup.json") == []
    result = dict(rig.gateway.setup(AGENT, params))
    assert errors(result, "tools/nm_setup.result.json") == []
    return result


def probe(rig: Rig, action: str, **kwargs: object) -> dict[str, Any]:
    return setup(rig, action, thing=THING, ref="soil_raw", **kwargs)


def point(rig: Rig, label: str, raw: int, **kwargs: object) -> dict[str, Any]:
    rig.port.plant.soil = raw
    return probe(rig, "calibrate_point", label=label, **kwargs)


def test_candidates_include_local_discovery_and_scoped_installed_things(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    site = rig.link.description["nm:site"]
    unpaired = {
        "model": rig.link.description["version"]["model"],
        "fw": site["fw"],
        "manifest": site["manifest"],
        "window_ms": 0,
        "paired": False,
    }
    rig.drivers.discovery["serial/nm05", "simulated:unpaired"] = unpaired
    rig.drivers.discovery["serial/nm05", "simulated:malformed"] = unpaired | {"secret": "private"}
    head = rig.journal.head()
    result = setup(rig, "candidates")
    assert result["journal_rev"] == head
    candidate, attached = result["candidates"]
    assert candidate == unpaired | {
        "locator": "simulated:unpaired",
        "binding": "serial/nm05",
        "where": "console",
    }
    assert attached["thing"] == THING and attached["paired"] and attached["where"] == "console"
    assert setup(rig, "check", thing=candidate["locator"])["refused"]["retry"] == "after_owner"
    assert rig.journal.head() == head


def test_checks_record_wiring_health_and_local_stop_without_enabling_outputs(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    original = deepcopy(rig.link.description)
    assert setup(rig, "check", thing=THING)["refused"]["field"] == "outputs_inhibited"
    remote = rig.session.call("stop", {"scope": "all", "cmd": "remote"})
    assert isinstance(remote, Result) and remote.result["state"] == "safe"
    assert not setup(rig, "check", thing=THING, step="wiring")["passed"]
    rig.link.wiring = (
        PinConnection("A0", "soil_raw", 3300, 3300),
        PinConnection("A0", "button", 5000, 3300),
    )
    bad = setup(rig, "check", thing=THING, step="wiring")
    assert not bad["passed"] and bad["outputs_inhibited"]
    assert {f["code"] for f in bad["findings"]} == {"pin_conflict", "voltage_domain"}
    rig.link.wiring = SIM_WIRING
    wired = setup(rig, "check", thing=THING, step="wiring")
    assert wired["passed"]
    assert setup(rig, "check", thing=THING, step="wiring") == wired

    # A remote stop does not fulfil the local stop check.
    assert not setup(rig, "check", thing=THING, step="stop_seen")["passed"]
    rig.port.press_local_stop()
    rig.gateway.tick()
    assert setup(rig, "check", thing=THING, step="stop_seen")["passed"]

    rig.port.plant.soil = None
    assert not setup(rig, "check", thing=THING, step="health")["passed"]
    rig.port.plant.soil = 24718
    health = setup(rig, "check", thing=THING)
    assert health["step"] == "health" and health["passed"]
    status = setup(rig, "status", thing=THING)["things"][0]
    assert status["state"] == "checked" and status["stop_tested"]
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    assert probe(rig, "calibrate_commit")["committed"]
    ready = setup(rig, "status", thing=THING)["things"][0]
    assert ready["state"] == "ready" and ready["next"] == "none"
    assert rig.cable.writes == 0 and rig.link.description == original
    assert all(value is None for value in rig.port.plant.outputs.values())


def test_wiring_requires_reported_inhibition(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.link.wiring = SIM_WIRING
    assert not rig.port.node.latched
    wiring = setup(rig, "check", thing=THING, step="wiring")
    assert wiring["refused"]["field"] == "outputs_inhibited"
    assert "outputs_inhibited" not in wiring and rig.cable.writes == 0


def test_stop_evidence_must_match_the_current_installation(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.link.wiring = SIM_WIRING
    for action in rig.link.description["actions"].values():
        action["nm:site"]["prereq"] = ["stop_tested"]
    remote = rig.session.call("stop", {"scope": "all", "cmd": "remote"})
    assert isinstance(remote, Result) and remote.result["state"] == "safe"
    for step in ("wiring", "health"):
        assert setup(rig, "check", thing=THING, step=step)["passed"]
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    assert probe(rig, "calibrate_commit")["committed"]
    status = setup(rig, "status", thing=THING)["things"][0]
    assert not status["stop_tested"] and status["state"] == "calibrated"

    rig.port.press_local_stop()
    rig.gateway.tick()
    assert setup(rig, "check", thing=THING, step="stop_seen")["passed"]
    assert setup(rig, "status", thing=THING)["things"][0]["state"] == "ready"
    rig.link.wiring = (*SIM_WIRING, PinConnection("A1", "aux", 3300, 3300))
    status = setup(rig, "status", thing=THING)["things"][0]
    assert not status["stop_tested"] and status["state"] == "paired"
    assert not setup(rig, "check", thing=THING, step="stop_seen")["passed"]


@pytest.mark.parametrize("field", ["health", "outputs_inhibited"])
def test_failed_health_recheck_supersedes_previous_pass(tmp_path: Path, field: str) -> None:
    rig = Rig(tmp_path)
    rig.link.wiring = SIM_WIRING
    rig.port.press_local_stop()
    rig.gateway.tick()
    for step in ("wiring", "health", "stop_seen"):
        assert setup(rig, "check", thing=THING, step=step)["passed"]
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    assert probe(rig, "calibrate_commit")["committed"]
    assert setup(rig, "status", thing=THING)["things"][0]["state"] == "ready"

    if field == "health":
        rig.cable.lose.add("health")
    else:
        rig.port.node.local_stop("lamp", False)
    failed = setup(rig, "check", thing=THING, step="health")
    assert failed["refused"]["field"] == field and "outputs_inhibited" not in failed
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    status = setup(rig, "status", thing=THING)["things"][0]
    assert status["state"] == "paired" and status["next"] == "check health"


def test_health_check_refuses_a_local_reset_during_sampling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    rig.port.press_local_stop()
    call = rig.session.call

    def reset_stop(method: str, params: dict[str, object]) -> object:
        if method == "read":
            rig.port.node.local_stop("lamp", False)
        return call(method, params)

    monkeypatch.setattr(rig.session, "call", reset_stop)
    result = setup(rig, "check", thing=THING, step="health")
    assert result["refused"]["field"] == "outputs_inhibited"
    assert "outputs_inhibited" not in result


def test_setup_rejects_delayed_batches_across_calls_and_probe_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    call = rig.session.call
    reads: list[Result] = []

    def capture(method: str, params: dict[str, object]) -> object:
        reply = call(method, params)
        if method == "read" and isinstance(reply, Result):
            reads.append(reply)
        return reply

    with monkeypatch.context() as patch:
        patch.setattr(rig.session, "call", capture)
        assert point(rig, "dry", 28000)["samples"] == [28000, 28000]

    def replay_batch() -> dict[str, Any]:
        pending = iter(reads)

        def replay(method: str, params: dict[str, object]) -> object:
            return next(pending) if method == "read" else call(method, params)

        with monkeypatch.context() as patch:
            patch.setattr(rig.session, "call", replay)
            return probe(rig, "calibrate_point", label="dry")

    assert replay_batch()["refused"]["reason"] == "unavailable"
    point(rig, "moist", 18000)
    cal = probe(rig, "calibrate_commit")["cal"]
    assert probe(rig, "probe_replaced")["voided_cal"] == cal
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    assert replay_batch()["refused"]["reason"] == "unavailable"
    rig.advance(1)
    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    point(rig, "dry", 28000)
    assert probe(rig, "calibrate_commit")["committed"]
    first = rig.journal.entries(kinds=("calibration_point",), key=SOIL)[0]
    assert first.body["observations"] == [
        {key: reply.result[key] for key in ("boot", "seq", "tick")} for reply in reads
    ]


@pytest.mark.parametrize("elapsed_ms", [0, 1000])
@pytest.mark.parametrize("collect_before_replacement", [False, True])
def test_setup_rejects_unseen_samples_taken_before_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    elapsed_ms: int,
    collect_before_replacement: bool,
) -> None:
    rig = Rig(tmp_path)
    if collect_before_replacement:
        point(rig, "dry", 28000)
    rig.port.plant.soil = 28000
    call = rig.session.call
    delayed = [call("read", {"refs": ["soil_raw"]}) for _ in range(2)]
    pending = iter(delayed)

    def replay(method: str, params: dict[str, object]) -> object:
        return next(pending) if method == "read" else call(method, params)

    rig.advance(elapsed_ms)
    probe(rig, "probe_replaced")
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    with monkeypatch.context() as patch:
        patch.setattr(rig.session, "call", replay)
        refused = probe(rig, "calibrate_point", label="dry")
    rig.advance(1)
    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    assert refused["refused"]["reason"] == "unavailable"
    point(rig, "dry", 28000)
    assert probe(rig, "calibrate_commit")["committed"]


def test_probe_replaced_without_health_voids_fit_and_waits_for_fresh_samples(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    cal = probe(rig, "calibrate_commit")["cal"]

    rig.cable.lose.add("health")
    assert probe(rig, "probe_replaced")["voided_cal"] == cal
    assert rig.gateway.state.calibration(SOIL) is None
    assert probe(rig, "calibrate_point", label="dry")["refused"]["field"] == "health"

    rig.cable.lose.clear()
    refused = point(rig, "dry", 28000)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    rig.advance(1)
    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    assert refused["refused"]["reason"] == "unavailable"
    point(rig, "dry", 28000)
    assert probe(rig, "calibrate_commit")["committed"]


def test_replacement_refreshes_boundary_without_pending_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    probe(rig, "probe_replaced")
    rig.advance(1)
    call = rig.session.call
    rig.port.plant.soil = 28000
    pending = iter([call("read", {"refs": ["soil_raw"]}) for _ in range(2)])
    probe(rig, "probe_replaced")

    def replay(method: str, params: dict[str, object]) -> object:
        return next(pending) if method == "read" else call(method, params)

    with monkeypatch.context() as patch:
        patch.setattr(rig.session, "call", replay)
        refused = probe(rig, "calibrate_point", label="dry")
    rig.advance(1)
    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    assert refused["refused"]["reason"] == "unavailable"


@pytest.mark.parametrize("previous", ["poll", "partial_batch"])
def test_setup_rejects_previously_observed_samples_after_gateway_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, previous: str
) -> None:
    rig = Rig(tmp_path)
    call = rig.session.call
    reads: list[Result] = []

    def capture(method: str, params: dict[str, object]) -> object:
        if method == "read" and reads:
            return None
        reply = call(method, params)
        if method == "read" and isinstance(reply, Result):
            reads.append(reply)
        return reply

    with monkeypatch.context() as patch:
        patch.setattr(rig.session, "call", capture)
        if previous == "poll":
            rig.gateway.tick()
        else:
            assert probe(rig, "calibrate_point", label="dry")["refused"]["reason"] == "unavailable"
    (seen,) = reads
    duplicate = Result(seen.id, dict(seen.result) | {"pack": [{"n": "soil_raw", "v": 28000}]})
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    pending = iter([duplicate])

    def replay(method: str, params: dict[str, object]) -> object:
        if method == "read":
            delayed = next(pending, None)
            if delayed is not None:
                return delayed
        return call(method, params)

    with monkeypatch.context() as patch:
        patch.setattr(rig.session, "call", replay)
        refused = probe(rig, "calibrate_point", label="dry")
    assert refused["refused"]["reason"] == "unavailable"
    assert not rig.journal.entries(kinds=("calibration_point",), key=SOIL)


def test_legacy_calibration_points_need_fresh_observations(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for label, raw in (("dry", 28000), ("moist", 18000)):
        rig.journal.append("calibration_point", {"label": label, "samples": [raw, raw]}, key=SOIL)
    assert not probe(rig, "calibrate_commit")["committed"]
    point(rig, "dry", 28000)
    assert not probe(rig, "calibrate_commit")["committed"]
    point(rig, "moist", 18000)
    assert probe(rig, "calibrate_commit")["committed"]


def test_calibration_requires_repeats_and_checks_the_full_reference_ranges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    assert not probe(rig, "calibrate_commit")["committed"]
    dry = point(rig, "dry", 28000, repeat=1)
    assert dry["samples"] == [28000] and dry["mean"] == 28000 and dry["spread"] == 0
    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    dry = point(rig, "dry", 28000)
    assert dry["points_collected"] == 2
    fresh = point(rig, "dry", 28000)
    assert fresh["journal_rev"] > dry["journal_rev"]
    assert fresh == dry | {"journal_rev": fresh["journal_rev"]}
    committed = probe(rig, "calibrate_commit")
    assert committed["committed"] and committed["points"] == 2
    assert probe(rig, "calibrate_commit") == committed

    # The means differ, but the ranges touch. An existing fit must also become unusable.
    readings = iter([24000, 24000, 28000, 18000, 18000, 24000])
    original = rig.port.plant.read

    def varying(ref: str) -> tuple[int | bool | str | None, str | None]:
        return (next(readings), None) if ref == "soil_raw" else original(ref)

    with monkeypatch.context() as patch:
        patch.setattr(rig.port.plant, "read", varying)
        dry = probe(rig, "calibrate_point", label="dry", repeat=2)
        moist = probe(rig, "calibrate_point", label="moist", repeat=2)
    assert dry["mean"] == 26000 and dry["spread"] == 4000 and moist["mean"] == 21000
    overlap = probe(rig, "calibrate_commit")
    assert not overlap["committed"] and "overlap" in overlap["reason"]
    assert probe(rig, "calibrate_commit") == overlap
    assert rig.gateway.state.calibration(SOIL) is None
    point(rig, "moist", 18000)
    assert probe(rig, "calibrate_commit")["committed"]


def test_probe_unplug_recovery_and_replacement_invalidate_calibrated_lineage(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    basil(rig)
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    cal = probe(rig, "calibrate_commit")["cal"]
    rig.gateway.tick()
    rig.port.plant.soil = 23000
    rig.advance(1000)
    rig.gateway.tick()
    index = rig.gateway.state.latest("basil/moisture_index")
    trend = rig.gateway.state.latest("basil/moisture_trend")
    assert index is not None and index["value"] == 0.5 and index.get("cal") == cal
    assert trend is not None and trend["state"] == "fresh" and trend.get("cal") == cal

    rig.port.plant.soil = None
    rig.advance(1000)
    rig.gateway.tick()
    for ref in (SOIL, "basil/moisture_index", "basil/moisture_trend"):
        fact = rig.gateway.state.latest(ref)
        assert fact is not None and fact["value"] is None and fact["state"] == "unknown"
        assert fact.get("why") == "open_circuit" and "last_valid" in fact
    assert probe(rig, "calibrate_point", label="dry")["refused"]["reason"] == "unavailable"
    rig.port.plant.soil = 23000
    rig.advance(1000)
    rig.gateway.tick()
    recovered = rig.gateway.state.latest("basil/moisture_index")
    assert recovered is not None and recovered["value"] == 0.5 and recovered.get("cal") == cal

    rule = record("rule-notify.json")
    rule["inputs"][0]["cal"] = cal
    unaffected = rule | {
        "id": "rule:unaffected",
        "inputs": [{k: v for k, v in rule["inputs"][0].items() if k != "cal"}],
    }
    rig.journal.append("rule", rule, key=rule["id"])
    rig.journal.append("rule", unaffected, key=str(unaffected["id"]))
    point(rig, "dry", 28000)
    old = rig.gateway.observe(READER, {"mode": "snapshot"})
    result = probe(rig, "probe_replaced")
    assert result["voided_cal"] == cal
    assert result["affected_facts"] == ["basil/moisture_index", "basil/moisture_trend"]
    assert result["suspended_rules"] == [rule["id"]]
    changed = rig.gateway.observe(READER, {"mode": "changes", "cursor": old["cursor"]})
    dependent: Any = changed["facts"]
    derived = [f for f in dependent if f["kind"] == "computed"]
    assert {f["fact"] for f in derived} == {"moisture_index", "moisture_trend"}
    assert all(
        f["state"] == "unknown" and f["why"] == "calibration_void" and "cal" not in f
        for f in derived
    )
    assert rig.gateway.state.calibration(SOIL) is None
    assert (
        rig.gateway.objective(AGENT, {"action": "status", "id": rule["id"]})["state"] == "suspended"
    )

    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    again = probe(rig, "probe_replaced")
    assert again["voided_cal"] == "none" and again["journal_rev"] == result["journal_rev"]
    assert not probe(rig, "calibrate_commit")["committed"]
    rig.advance(1000)
    rig.gateway.tick()
    raw = rig.gateway.state.latest(SOIL)
    assert raw is not None and raw["state"] == "fresh" and "cal" not in raw
    for ref in result["affected_facts"]:
        unknown = rig.gateway.state.latest(ref)
        assert unknown is not None and unknown["state"] == "unknown"
        assert unknown.get("why") == "calibration_void" and "last_valid" in unknown

    point(rig, "moist", 18000)
    assert not probe(rig, "calibrate_commit")["committed"]
    point(rig, "dry", 27000)
    fresh_cal = probe(rig, "calibrate_commit")["cal"]
    assert fresh_cal != cal
    rig.advance(1000)
    rig.gateway.tick()
    new_index = rig.gateway.state.latest("basil/moisture_index")
    new_trend = rig.gateway.state.latest("basil/moisture_trend")
    assert new_index is not None and new_index.get("cal") == fresh_cal
    assert new_trend is not None and new_trend["state"] == "unknown"


@pytest.mark.parametrize("ref", [SOIL, "basil/moisture_index", "basil/moisture_trend"])
def test_recalibration_suspends_acting_rule_without_pinned_cal(tmp_path: Path, ref: str) -> None:
    rig = Rig(tmp_path)
    basil(rig)
    # The probe readings and resulting calibration are simulated.
    point(rig, "dry", 28000)
    point(rig, "moist", 18000)
    old_cal = probe(rig, "calibrate_commit")["cal"]
    rig.gateway.tick()
    fact = rig.gateway.state.latest(ref)
    assert fact is not None and fact.get("cal") == old_cal

    proposal = acting_proposal()
    proposal["inputs"][0].update(ref=ref, producer=fact["producer"], kind=fact["kind"])
    assert "cal" not in proposal["inputs"][0]
    proposal["condition"].update(op="gt", value=65000)
    made: Any = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
    rehearse(rig, made["rule"])
    approval = record("approval-rule.json")
    approval["subject_digest"] = made["digest"]
    approval["producers"] = [{"ref": ref, "producer": fact["producer"]}]
    rig.service.put_approval(approval)
    rig.gateway.tick()
    status = {"action": "status", "id": proposal["id"]}
    assert rig.gateway.routine(AGENT, status)["state"] == "armed"

    point(rig, "dry", 26010)
    point(rig, "moist", 25990)
    assert probe(rig, "calibrate_commit")["cal"] != old_cal
    assert rig.gateway.routine(AGENT, status)["state"] == "suspended"


def test_setup_refusals_do_not_commission_hidden_or_unavailable_inputs(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    before = rig.journal.head()
    with pytest.raises(ScopeError, match="scope setup"):
        rig.gateway.setup(READER, {"action": "candidates"})
    assert setup(rig, "check", thing="absent")["refused"]["bound"] == "console"
    for ref, reason in (("cover", "denied"), ("button", "unsupported"), ("lamp", "denied")):
        response = setup(rig, "probe_replaced", thing=THING, ref=ref)
        assert response["refused"]["reason"] == reason
    assert probe(rig, "calibrate_point", label="wet")["refused"]["field"] == "label"
    assert probe(rig, "calibrate_point", label="dry", repeat=1000)["refused"]["bound"] == 16
    rig.cable.lose.add("read")
    assert probe(rig, "calibrate_point", label="dry")["refused"]["retry"] == "later"
    assert rig.journal.head() == before
    rig.cable.lose.add("health")
    assert setup(rig, "check", thing=THING)["refused"]["field"] == "health"
    failed = rig.journal.last("setup_check", f"{THING}/health")
    assert failed is not None and failed.body["passed"] is False and rig.cable.writes == 0
