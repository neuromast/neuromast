"""Readiness is a projection of dependencies, never an observed board or model result."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, Program, Site, boards, initialize, managed, peers, preflight
from neuromast.fleet.models import Generation, Ollama
from neuromast.fleet.plan import Plan
from neuromast.fleet.readiness import readiness
from neuromast.fleet.server import Surface
from neuromast.gateway.times import system_clock

from .test_pi import example
from .test_preflight_host import scripted_host_metadata


def bound(name: str) -> Plan:
    site = Site.model_validate(example(name, "site"))
    return Plan.build(site, Program.model_validate(example(name, "program")))


@pytest.mark.parametrize("link", [True, False])
@pytest.mark.parametrize(
    ("inventory", "allow_pull", "state", "ok"),
    [
        ("matched", False, "digest_matched", True),
        ("missing", True, "missing", True),
        ("missing", False, "missing", False),
        ("mismatch", True, "digest_mismatch", False),
        ("offline", True, "unknown", False),
    ],
)
def test_peer_and_model_are_checked_separately_without_contacting_devices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    link: bool,
    inventory: str,
    allow_pull: bool,
    state: str,
    ok: bool,
) -> None:
    scripted_host_metadata(tmp_path, monkeypatch)
    raw = example("pi-jetson", "site")
    model = raw["devices"]["edge"]["models"]["local"]
    model.update(allow_pull=allow_pull, require_gpu=True)
    sha = model["sha256"] if inventory == "matched" else "f" * 64
    tags = {model["tag"]: sha} if inventory != "missing" else {}
    home = tmp_path / "site"
    initialize(home, Site.model_validate(raw))
    with Fleet(home) as fleet:
        review = fleet.plan(Program.model_validate(example("pi-jetson", "program")))
        events = fleet.history()
    target = {"revision": review["revision"]}
    with (
        patch.object(boards, "host_info", return_value={"jetson": True}),
        patch.object(preflight, "_jetson", return_value="scripted"),
        patch.object(preflight, "_accessible", return_value=True),
        patch.object(preflight, "importlib"),
        patch.object(peers, "ssh_client", side_effect=None if link else OSError),
        patch.object(Ollama, "tags", return_value=tags) as listing,
        patch.object(Ollama, "_api", side_effect=AssertionError),
        patch.object(boards, "mpremote", side_effect=AssertionError),
        patch.object(peers, "fetch", side_effect=AssertionError),
    ):
        if inventory == "offline":
            listing.side_effect = OSError("private diagnostic")
        answer = Surface(home, "propose").call("nm_fleet_preflight", target)
        listing.assert_called_once_with()
    assert not answer.is_error and answer.structured_content
    response = answer.structured_content
    assert response["next"] == ("owner_review" if link and ok else "resolve_checks")
    (check,) = [c for c in response["checks"] if c["dependency"] == "model.local"]
    assert check["model_state"] == state and check["ok"] is ok
    info = response["readiness"]
    assert info["physical_verification"] == "requires_separate_witness"
    assert info["fixture_dependent_steps"] == []
    assert info["blocked_steps"] == (
        ["dry_index", "advice", "summary"] if not link else [] if ok else ["summary"]
    )
    devices = info["devices"]
    assert set(devices) == {"satellite", "edge", "room"}
    assert devices["room"]["steps"] == ["humidity", "temperature"]
    assert devices["room"]["profile"] == "esp32-c3"
    assert devices["room"]["deployment"] == "ram"
    assert "confirm_repl_interruption_is_safe" in devices["room"]["owner_checks"]
    assert "check_origin_loss_and_recovery" in devices["satellite"]["owner_checks"]
    assert "verify_required_gpu_allocation" in devices["edge"]["owner_checks"]
    for private in (
        str(tmp_path),
        "/dev/",
        "/home/",
        "111111111111",
        model["sha256"],
        "private diagnostic",
    ):
        assert private not in json.dumps(response)
    with Fleet(home) as fleet:
        assert fleet.history() == events
        assert fleet.review(review["revision"]) == review
        assert fleet.status()["health"] == "idle"


@pytest.mark.parametrize("supervised", [False, True])
def test_missing_model_needs_restoration_only_on_the_running_revision(
    tmp_path: Path, supervised: bool
) -> None:
    site = example("model", "site")
    host = site["devices"]["edge"]
    model = host["models"]["local"]
    model["allow_pull"] = True
    if supervised:
        host["managed_ollama"] = {
            "executable": "/private/command",
            "digest": "sha256:" + "b" * 64,
            "models_dir": "/private/weights",
        }
    initialize(tmp_path, Site.model_validate(site))
    program = Program.model_validate(example("model", "program"))
    with (
        Fleet(tmp_path) as fleet,
        patch.object(Ollama, "_api", side_effect=AssertionError),
        patch.object(managed, "check_host", return_value=2048),
        patch.object(managed, "cached", return_value=False) as cache,
        patch.object(Ollama, "tags", return_value={}) as tags,
    ):
        revision = fleet.plan(program)["revision"]
        fleet.authorize(revision, approve=True)
        with (
            patch.object(managed.Runtimes, "client", return_value=Ollama(11434)),
            patch.object(Ollama, "verify"),
            patch.object(
                Ollama,
                "generate",
                side_effect=[Generation(label, 0) for label in ("inspect", "wait", "inspect")],
            ),
        ):
            assert fleet.deploy(revision)["outcome"] == "ok"
        candidate = fleet.plan(program.model_copy(update={"name": "candidate"}))["revision"]
        assert fleet.deploy(revision)["outcome"] == "already_active"
        history = fleet.history()
        with patch.object(managed.Runtimes, "client", side_effect=AssertionError):
            active = fleet.preflight(revision)
            assert active["next"] == "resolve_checks"
            assert active["readiness"]["blocked_steps"] == ["summary"]
            missing = active["checks"][-1]
            assert missing["model_state"] == "missing" and not missing["ok"]
            assert "restore the pinned model" in missing["detail"]
            staged = fleet.preflight(candidate)
            assert staged["next"] == "owner_review"
            assert staged["checks"][-1]["ok"] and staged["readiness"]["blocked_steps"] == []
            cache.return_value = True
            tags.return_value = {model["tag"]: model["sha256"]}
            restored = fleet.preflight(revision)
            assert restored["checks"][-1]["ok"] and restored["readiness"]["blocked_steps"] == []
            cache.return_value = False
            tags.return_value = {}
            assert fleet.history() == history
            fleet.stop()
            stopped = fleet.preflight(revision)
            assert stopped["next"] == "deploy"
            assert stopped["checks"][-1]["detail"] == "download on approved deployment"
            assert stopped["readiness"]["blocked_steps"] == []
            assert (cache.call_count, tags.call_count) == ((4, 0) if supervised else (0, 4))


def test_only_used_pi_channels_and_their_dependants_are_blocked() -> None:
    plan = bound("pi-pico")
    missing = [{"device": "pot", "dependency": "serial", "ok": False}]
    result = readiness(plan, missing)
    assert result["blocked_steps"] == ["raw", "dry_index", "check_probe"]
    pi, pot = result["devices"]["pi"], result["devices"]["pot"]
    assert pi["kind"] == "pi_zero_2w" and "compare_host_counters" in pi["owner_checks"]
    assert pot["profile"] == "pico" and "calibrate_adc_and_test_disconnect" in pot["owner_checks"]
    assert (
        readiness(plan, [{"device": "host", "dependency": "clock", "ok": False}])["blocked_steps"]
        == plan.order
    )
    counters = bound("pi-zero")
    fail = [{"device": "pi", "dependency": "memory_available_mib", "ok": False}]
    assert readiness(counters, fail)["blocked_steps"] == ["memory", "low_memory"]


def test_board_batch_keeps_all_used_steps_and_resident_owner_checks() -> None:
    raw = example("picobricks", "site")
    raw["devices"]["carrier"]["deployment"] = "resident"
    raw["devices"]["unused"] = {"kind": "jetson"}
    program = Program.model_validate(example("picobricks", "program"))
    plan = Plan.build(Site.model_validate(raw), program)
    assert len(plan.operations) == 1
    devices = readiness(plan, [])["devices"]
    assert set(devices) == {"carrier"}
    carrier = devices["carrier"]
    assert carrier["steps"] == plan.order
    assert carrier["deployment"] == "resident"
    assert {
        "verify_boot_file_and_reset_recovery",
        "verify_idle_change_and_return",
        "compare_with_reference_sensor",
    } <= set(carrier["owner_checks"])
    assert "confirm_repl_interruption_is_safe" not in carrier["owner_checks"]


def test_standalone_gpio_needs_its_host_but_no_unused_counter() -> None:
    plan = bound("pi-contact")
    wrong_host = [{"device": "pi", "dependency": "pi_zero_2w", "ok": False}]
    assert readiness(plan, [])["blocked_steps"] == []
    info = readiness(plan, wrong_host)
    assert info["blocked_steps"] == ["closed"]
    assert info["devices"]["header"]["host"] == "pi"
    assert info["devices"]["pi"]["owner_checks"] == ["confirm_physical_host"]


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        ("gpio", ["closed"]),
        ("gpiod", ["closed"]),
        ("memory_available_mib", ["memory", "low_memory"]),
        ("pi_zero_2w", ["closed", "memory", "low_memory"]),
        ("clock", ["closed", "memory", "reference", "low_memory"]),
    ],
)
def test_gpio_and_host_failures_follow_their_dependencies_but_clock_blocks_the_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, expected: list[str]
) -> None:
    scripted_host_metadata(tmp_path, monkeypatch)
    if fault == "memory_available_mib":
        (tmp_path / "proc" / "meminfo").unlink()
    site = example("pi-contact", "site")
    site["devices"]["test"] = {"kind": "fixture", "family": "switch", "values": {"idle": True}}
    program = example("pi-contact", "program")
    program["steps"].update(
        memory={"op": "read", "device": "pi", "channel": "memory_available_mib"},
        low_memory={"op": "threshold", "source": "memory", "test": "below", "value": 64},
        reference={"op": "read", "device": "test", "channel": "idle"},
    )
    initialize(tmp_path, Site.model_validate(site))
    with (
        Fleet(tmp_path) as fleet,
        patch.object(preflight.gpio, "available", return_value=fault != "gpiod"),
        patch.object(boards, "host_info", return_value={"pi_zero_2w": fault != "pi_zero_2w"}),
        patch.object(preflight, "_accessible", return_value=fault != "gpio"),
    ):
        revision = fleet.plan(Program.model_validate(program))["revision"]
        if fault == "clock":
            fleet.db.execute("UPDATE slot SET last_io=?", (system_clock() + 60_000,))
            fleet.db.commit()
        result = fleet.preflight(revision)
    assert result["next"] == "resolve_checks"
    assert [c["dependency"] for c in result["checks"] if not c["ok"]] == [fault]
    assert result["readiness"]["blocked_steps"] == expected
    assert result["readiness"]["fixture_dependent_steps"] == ["reference"]


def test_optional_gpu_and_missing_humidity_do_not_invalidate_host_or_soil() -> None:
    plan = bound("jetson")
    unavailable = [{"device": "room", "dependency": "mpremote", "ok": False}]
    info = readiness(plan, unavailable)
    assert info["blocked_steps"] == ["humidity", "temperature", "advice", "summary"]
    assert "verify_gpu_allocation_if_claimed" in info["devices"]["edge"]["owner_checks"]
    assert "verify_required_gpu_allocation" not in info["devices"]["edge"]["owner_checks"]


def test_mixed_sources_keep_missing_evidence_separate_from_simulation() -> None:
    site = example("model", "site")
    site["devices"]["room"] = {
        "kind": "gateway",
        "port": 12345,
        "token_file": "/private/access",
        "producers": {"temperature": "private producer"},
    }
    site["devices"]["sensor"] = {
        "kind": "adapter",
        "executable": "/private/driver",
        "digest": "sha256:" + "a" * 64,
        "inputs": 1,
        "output": "text",
        "fact_kind": "inferred",
    }
    program = example("model", "program")
    program["steps"]["caption"] = {"op": "invoke", "device": "sensor", "inputs": ["summary"]}
    plan = Plan.build(Site.model_validate(site), Program.model_validate(program))
    missing = [{"device": "room", "dependency": "gateway", "ok": False}]
    info = readiness(plan, missing)
    assert info["fixture_dependent_steps"] == ["raw", "dry_index", "advice", "summary", "caption"]
    assert info["blocked_steps"] == ["warmth", "advice", "summary", "caption"]
    assert info["devices"]["room"]["owner_checks"] == ["verify_gateway_access_and_fact_origin"]
    assert info["devices"]["sensor"]["owner_checks"] == [
        "verify_read_only_worker_and_reference_output"
    ]
    assert "private" not in json.dumps(info)


def test_full_inventory_response_scales_with_steps_without_expanding_sources() -> None:
    template = example("pi-pico", "site")["devices"]["pot"]
    devices = {
        f"board_{n:026}": dict(template, uid=f"{n:016x}", port=f"/dev/ttyUSB{n}") for n in range(32)
    }
    steps = {
        f"input_{n:026}": {"op": "read", "device": name, "channel": "soil"}
        for n, name in enumerate(devices)
    }
    plan = Plan.build(
        Site.model_validate({"version": 1, "devices": devices}),
        Program.model_validate({"version": 1, "name": "batch", "interval_s": 60, "steps": steps}),
    )
    failed = [{"device": name, "dependency": "serial", "ok": False} for name in devices]
    info = readiness(plan, failed)
    assert info["blocked_steps"] == plan.order
    assert len(info["devices"]) == 32
    assert len(json.dumps(info).encode()) < 16 * 1024


@pytest.mark.parametrize(
    ("cached", "expected"),
    [
        (True, "manifest_matched"),
        (False, "missing"),
        ("managed_pin_changed", "digest_mismatch"),
        ("managed_cache_invalid", "unknown"),
        ("managed_binary_changed", None),
    ],
)
def test_cached_manifest_never_proves_inference_or_removes_simulated_inputs(
    cached: bool | str, expected: str | None
) -> None:
    site = example("model", "site")
    site["devices"]["edge"]["managed_ollama"] = {
        "executable": "/private/command",
        "digest": "sha256:" + "b" * 64,
        "models_dir": "/private/weights",
    }
    plan = Plan.build(
        Site.model_validate(site), Program.model_validate(example("model", "program"))
    )
    with (
        patch.object(managed, "check_host", return_value=2048) as host,
        patch.object(managed, "cached", return_value=cached) as cache,
        patch.object(Ollama, "_api", side_effect=AssertionError),
    ):
        if isinstance(cached, str):
            probe = host if cached == "managed_binary_changed" else cache
            probe.side_effect = managed.ManagedError(cached)
        checks = preflight.preflight(plan)
    assert checks[-1].get("model_state") == expected
    info = readiness(plan, checks)
    assert info["fixture_dependent_steps"] == plan.order
    assert info["blocked_steps"] == ([] if cached is True else ["summary"])
    assert "verify_model_answers" in info["devices"]["edge"]["owner_checks"]
    assert "/private" not in json.dumps([checks, info])
