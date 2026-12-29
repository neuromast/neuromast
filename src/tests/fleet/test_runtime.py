import json
import os
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

import mcp
import pytest
from mcp.client.stdio import StdioServerParameters
from pydantic import ValidationError

from neuromast.cli import main
from neuromast.fleet import Fleet, Program, Site, boards, cycle, freshness, initialize, runtime
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Obj, Replay, decode
from neuromast.gateway.times import iso, system_clock


def demo(name: str) -> Obj:
    return decode(files("neuromast.fleet").joinpath(f"demo-{name}.json").read_bytes())


def setup(home: Path) -> None:
    initialize(home, Site.model_validate(demo("site")))


def candidate(name: str = "plot") -> Program:
    return Program.model_validate(demo("program") | {"name": name})


def test_full_cli_lifecycle_and_restart(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def command(*args: str, code: int = 0) -> Obj:
        assert main(["fleet", "--home", str(tmp_path), *args]) == code
        result = capsys.readouterr()
        return json.loads(result.out or result.err)

    rev = command("init", "--demo")["revision"]
    assert command("preflight", rev) == {
        "revision": rev,
        "checks": [],
        "next": "deploy",
        "readiness": {
            "physical_verification": "requires_separate_witness",
            "fixture_dependent_steps": ["raw", "warmth", "dry_index", "advice"],
            "blocked_steps": [],
            "devices": {
                "pot": {
                    "kind": "fixture",
                    "family": "pico",
                    "steps": ["raw"],
                    "owner_checks": [],
                },
                "room": {
                    "kind": "fixture",
                    "family": "esp32",
                    "steps": ["warmth"],
                    "owner_checks": [],
                },
                "edge": {"kind": "linux", "steps": ["advice"], "owner_checks": []},
            },
        },
    }
    assert "exists" in command("init", "--demo", code=1)["error"]
    assert command("review", rev)["next"] == "deploy"
    assert command("deploy", rev)["outcome"] == "ok"
    assert command("deploy", rev)["outcome"] == "already_active"
    facts = command("run", rev)["facts"]
    assert facts["advice"]["value"] == "inspect_pot"
    assert facts["advice"]["simulated"]
    assert facts["dry_index"]["value"] == 98
    assert command("status")["active"] == rev
    assert command("history", "--limit", "1")["events"][0]["action"] == "run"
    assert not command("stop")["running"]
    assert "active" in command("run", rev, code=1)["error"]
    assert command("demo")["outcome"] == "ok"
    assert command("schema", "program")["additionalProperties"] is False
    assert command("schema", "site")["additionalProperties"] is False


@pytest.mark.anyio
async def test_real_stdio_agent_sees_only_allowed_tools(tmp_path: Path) -> None:
    setup(tmp_path)
    command = ["-m", "neuromast.cli", "fleet", "--home", str(tmp_path), "serve"]
    async with mcp.Client(StdioServerParameters(command=sys.executable, args=command)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == {
            "nm_fleet_inventory",
            "nm_fleet_status",
            "nm_fleet_history",
            "nm_fleet_review",
        }
        assert (await client.call_tool("nm_fleet_stop", {})).is_error
    async with mcp.Client(
        StdioServerParameters(command=sys.executable, args=[*command, "--operate"])
    ) as client:

        async def call(tool: str, **args: Any) -> Obj:
            reply = await client.call_tool("nm_fleet_" + tool, args)
            assert not reply.is_error, reply.content
            return dict(reply.structured_content or {})

        assert (await call("inventory"))["devices"]["pot"]["channels"] == ["soil"]
        assert (await client.call_tool("nm_fleet_approve", {})).is_error
        assert (await client.call_tool("nm_fleet_plan", {"program": {}})).is_error
        revision = (await call("plan", program=demo("program")))["revision"]
        checked = await call("preflight", revision=revision)
        assert checked["next"] == "deploy"
        assert "advice" in checked["readiness"]["fixture_dependent_steps"]
        assert checked["readiness"]["physical_verification"] == "requires_separate_witness"
        assert (await call("review", revision=revision))["next"] == "deploy"
        loss = await call("replay", revision=revision, readings={"raw": None, "warmth": 26})
        assert loss["facts"]["advice"]["state"] == "unknown"
        assert loss["facts"]["warmth"]["value"] == 26
        assert (await call("deploy", revision=revision))["outcome"] == "ok"
        assert (await call("run", revision=revision))["facts"]["advice"]["simulated"]
        assert (await call("status"))["active"] == revision
        assert not (await call("stop"))["running"]


def test_rollback_and_canonical_revisions(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        first = fleet.plan(candidate())["revision"]
        reordered: Obj = demo("program") | {"name": "plot"}
        reordered["steps"] = dict(reversed(list(reordered["steps"].items())))
        assert first == fleet.plan(Program.model_validate(reordered))["revision"]
        second = fleet.plan(candidate("balcony"))["revision"]
        fleet.deploy(first)
        fleet.deploy(second)
        assert fleet.status()["previous"] == first
        with pytest.raises(ValueError, match="previous"):
            fleet.rollback(second)
        assert fleet.rollback(first)["outcome"] == "ok"
        assert fleet.status()["previous"] == second
        assert fleet.status()["active"] == first


def test_loss_propagates_and_bad_staging_keeps_last_good(tmp_path: Path) -> None:
    site = demo("site")
    site["devices"]["pot"]["values"]["bad"] = None
    initialize(tmp_path, Site.model_validate(site))
    broken = demo("program")
    broken["steps"]["raw"]["channel"] = "bad"
    with Fleet(tmp_path) as fleet:
        good = fleet.plan(candidate())["revision"]
        fleet.deploy(good)
        result = fleet.deploy(fleet.plan(Program.model_validate(broken))["revision"])
        assert result["outcome"] == "failed"
        facts = result["facts"]
        assert facts["raw"]["state"] == "unknown"
        assert facts["advice"]["value"] is None
        assert facts["advice"]["reason"] == "input_unavailable"
        assert facts["warmth"]["state"] == "fresh"
        assert fleet.status()["active"] == good


def test_expiry_preserves_historical_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        now = system_clock()
        monkeypatch.setattr(runtime, "system_clock", lambda: now + 61_000)
        status = fleet.status()
        assert status["health"] == "degraded"
        assert status["last"]["outcome"] == "ok"
        assert status["last"]["facts"]["advice"]["state"] == "unknown"
        assert status["issues"]["advice"] == "expired_or_clock_changed"
        assert fleet.history(1)[0]["result"]["facts"]["advice"]["state"] == "fresh"


def test_status_tracks_cooldown_and_watch_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = system_clock()
    for module in (runtime, cycle):
        monkeypatch.setattr(module, "system_clock", lambda: now)
    monkeypatch.setattr(freshness, "elapsed_ms", lambda: 0)

    def read(channel: str) -> float:
        assert channel == "memory_available_mib"
        return 123.0

    monkeypatch.setattr(cycle, "host_read", read)
    setup(tmp_path)
    program = demo("program")
    program["steps"]["memory"] = {"op": "read", "device": "edge", "channel": "memory_available_mib"}
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(program))["revision"]
        assert fleet.status()["health"] == "idle"
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["outcome"] == "ok"
        initial = fleet.status()
        assert initial["health"] == "healthy" and initial["issues"] == {}
        assert initial["cooldown_ms"] == 5000
        assert initial["next_sample_at"] is None
        with fleet.supervisor():
            assert fleet.status()["next_sample_at"] == iso(now + 30000)
            now += 5000
            assert fleet.status()["cooldown_ms"] == 0
            assert fleet.run(rev)["outcome"] == "ok"
            assert fleet.status()["next_sample_at"] == iso(now + 30000)
            fleet.stop()
            stopped = fleet.status()
            assert stopped["health"] == "stopped" and stopped["next_sample_at"] is None
            assert "cooldown_ms" not in stopped


def test_inventory_change_invalidates_old_revision(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        (tmp_path / "site.json").write_text(json.dumps(demo("site") | {"min_interval_s": 15}))
        assert not fleet.status()["enabled"]
        assert fleet.status()["health"] == "blocked"
        with pytest.raises(ValueError, match="changed"):
            fleet.run(rev)
        assert fleet.plan(candidate())["revision"] != rev
        os.chmod(tmp_path / "site.json", 0o644)
        with pytest.raises(PermissionError):
            fleet.site()


@pytest.mark.parametrize(
    "patch",
    [
        {"op": "read", "device": "room", "channel": "absent"},
        {"op": "read", "device": "no_such_device", "channel": "soil"},
        {"op": "read", "device": "pot", "channel": "soil", "port": "/dev/other"},
        {"op": "scale", "source": "dry_index", "factor": 1, "unit": "%"},
        {"op": "scale", "source": "missing", "factor": 1, "unit": "%"},
        {"op": "scale", "source": "warmth", "factor": float("inf"), "unit": "%"},
        {"op": "invoke", "device": "room", "inputs": []},
        {
            "op": "generate",
            "device": "edge",
            "model": "unregistered",
            "inputs": [],
            "instruction": "test",
        },
        {"op": "exec", "script": "no"},
    ],
)
def test_invalid_programs_never_run(patch: Obj) -> None:
    bad = demo("program")
    bad["steps"]["raw"] = patch
    with pytest.raises((ValidationError, ValueError)):
        Plan.build(Site.model_validate(demo("site")), Program.model_validate(bad))


def test_invalid_json_and_interval() -> None:
    for raw in (b'{"x":5,"x":0}', b"null", b"[]", b"x" * 131073):
        with pytest.raises(ValueError):
            decode(raw)
    with pytest.raises(ValueError, match="interval"):
        Plan.build(
            Site.model_validate(demo("site")),
            Program.model_validate(demo("program") | {"interval_s": 1}),
        )


def test_inventory_size_is_checked_before_initializing(tmp_path: Path) -> None:
    fixture = {
        "kind": "fixture",
        "family": "test",
        "values": {f"v{i}": "x" * 512 for i in range(32)},
    }
    large = Site.model_validate({"version": 1, "devices": {f"d{i}": fixture for i in range(9)}})
    with pytest.raises(ValueError, match="128 KiB"):
        initialize(tmp_path, large)
    assert not (tmp_path / "site.json").exists()


def test_stop_preempts_activation_and_concurrent_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet, Fleet(tmp_path) as other:
        rev = fleet.plan(candidate())["revision"]

        def interrupt(*args: Any) -> str:
            with pytest.raises(ValueError, match="already running"):
                other.deploy(rev)
            other.stop()
            return "inspect_pot"

        monkeypatch.setattr(cycle, "classify", interrupt)
        assert fleet.deploy(rev)["outcome"] == "cancelled"
        assert fleet.status()["active"] is None


def test_jetson_fails_closed_on_other_hardware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = demo("site")
    site["devices"]["edge"] = {"kind": "jetson"}
    initialize(tmp_path, Site.model_validate(site))
    monkeypatch.setattr(boards, "host_info", lambda: {"jetson": False})
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["reason"] == "run_on_registered_jetson"
        assert not fleet.status()["running"]


def test_model_and_bench_templates_compile() -> None:
    templates = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    for name in ("bench", "model", "jetson"):
        site = Site.model_validate_json((templates / f"{name}-site.json").read_bytes())
        program = Program.model_validate_json((templates / f"{name}-program.json").read_bytes())
        plan = Plan.build(site, program)
        assert not plan.local_only
        assert len(plan.scripts) == (0 if name == "model" else 2)


def test_supervisor_is_exclusive_and_tracks_the_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neuromast.fleet import cli

    setup(tmp_path)
    with Fleet(tmp_path) as fleet, Fleet(tmp_path) as peer:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        assert not fleet.status()["watching"]
        with fleet.supervisor():
            assert peer.status()["watching"]
            with pytest.raises(ValueError, match="already watches"), peer.supervisor():
                pytest.fail("a second supervisor started")
            monkeypatch.setattr(cli, "system_clock", lambda: system_clock() + 31_000)

            def exit_loop(delay: int) -> None:
                raise KeyboardInterrupt

            monkeypatch.setattr(cli.time, "sleep", exit_loop)
            with pytest.raises(KeyboardInterrupt):
                cli.watch(fleet)
            assert fleet.history(1)[0]["action"] == "run"
        assert not fleet.status()["watching"]
        peer.authorize(rev, approve=False)
        with pytest.raises(PermissionError):
            fleet.deploy(rev)


def test_invalid_step_types_are_rejected_before_io() -> None:
    raw = demo("program")
    raw["steps"]["bad"] = {"op": "scale", "source": "advice", "factor": 2, "unit": "K"}
    with pytest.raises(ValueError, match="numeric"):
        Plan.build(Site.model_validate(demo("site")), Program.model_validate(raw))


def test_offline_replay_never_reaches_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("unexpected device operation during replay")

    for module, attr in [
        (boards, "mpremote"),
        (boards, "host_info"),
        (cycle, "host_read"),
        (boards, "sample"),
        (cycle, "Ollama"),
    ]:
        monkeypatch.setattr(module, attr, forbidden)
    templates = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    for name in ("bench", "model", "jetson"):
        site = Site.model_validate_json((templates / f"{name}-site.json").read_bytes())
        program = Program.model_validate_json((templates / f"{name}-program.json").read_bytes())
        home = tmp_path / name
        initialize(home, site)
        with Fleet(home) as fleet:
            rev = fleet.plan(program)["revision"]
            inputs: Obj = (
                decode((templates / "bench-readings.json").read_bytes())
                if name != "model"
                else {"raw": 27800, "warmth": 26}
            )
            facts = fleet.replay(Replay(revision=rev, readings=inputs))["facts"]
            assert facts["advice"]["value"] == "inspect_pot"
            assert all(f["simulated"] for f in facts.values())
            if name in ("model", "jetson"):
                assert facts["summary"]["reason"] == "not_run_in_replay"
            inputs["raw"] = None
            assert (
                fleet.replay(Replay(revision=rev, readings=inputs))["facts"]["advice"]["value"]
                is None
            )
            assert not fleet.status()["running"]
            with pytest.raises(ValueError, match="provide exactly"):
                fleet.replay(Replay(revision=rev, readings={}))


def test_inventory_disappears_during_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup(tmp_path)

    def replace_inventory(*args: Any) -> str:
        (tmp_path / "site.json").write_text("invalid")
        return "inspect_pot"

    monkeypatch.setattr(cycle, "classify", replace_inventory)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        assert fleet.deploy(rev)["outcome"] == "cancelled"
        assert fleet.history(1)[0]["result"]["outcome"] == "cancelled"
        assert not fleet.status()["active"]


def test_boolean_is_not_a_version_or_sample_count() -> None:
    with pytest.raises(ValidationError):
        Site.model_validate(demo("site") | {"version": True})
    raw = demo("program")
    raw["steps"]["raw"]["samples"] = True
    with pytest.raises(ValidationError):
        Program.model_validate(raw)


def test_approval_and_start_share_a_transaction(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.authorize(rev, approve=True)
        statements: list[str] = []
        fleet.db.set_trace_callback(statements.append)
        assert fleet.deploy(rev)["outcome"] == "ok"
        start = statements.index("BEGIN IMMEDIATE")
        approval = next(i for i, s in enumerate(statements) if "FROM plans WHERE" in s)
        generation = next(i for i, s in enumerate(statements) if "JOIN revocations" in s)
        assert start < approval < generation < statements.index("COMMIT")


@pytest.mark.parametrize("reapprove", [False, True])
def test_revoke_during_start_cancels_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reapprove: bool
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet, Fleet(tmp_path) as owner:
        rev = fleet.plan(candidate())["revision"]
        # A previous revocation must not invalidate a new, approved attempt.
        owner.authorize(rev, approve=False)
        owner.authorize(rev, approve=True)

        def revoke(*args: Any) -> str:
            owner.authorize(rev, approve=False)
            if reapprove:
                owner.authorize(rev, approve=True)
            return "inspect_pot"

        with monkeypatch.context() as patch:
            patch.setattr(cycle, "classify", revoke)
            assert fleet.deploy(rev)["outcome"] == "cancelled"
        assert fleet.status()["active"] is None
        if reapprove:
            assert fleet.deploy(rev)["outcome"] == "ok"
        else:
            with pytest.raises(PermissionError):
                fleet.deploy(rev)


@pytest.mark.parametrize("during_run", [False, True])
def test_revoke_only_interrupts_its_own_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, during_run: bool
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet, Fleet(tmp_path) as owner:
        rev = fleet.plan(candidate())["revision"]
        other = fleet.plan(candidate("balcony"))["revision"]
        if during_run:
            assert fleet.deploy(rev)["outcome"] == "ok"
        else:
            assert fleet.deploy(other)["outcome"] == "ok"

        def revoke_other(*args: Any) -> str:
            owner.authorize(other, approve=False)
            return "inspect_pot"

        monkeypatch.setattr(cycle, "classify", revoke_other)
        operation = fleet.run if during_run else fleet.deploy
        assert operation(rev)["outcome"] == "ok"
        assert fleet.status()["active"] == rev
        assert fleet.status()["running"]
        assert fleet.review(other)["revoked"]


@pytest.mark.parametrize(
    ("wet", "dry"), [(123, 123), (-1, 500), (0, 65536), (123.5, 801), (True, 88)]
)
def test_calibration_requires_distinct_valid_adc_endpoints(wet: object, dry: int) -> None:
    raw = demo("program")
    raw["steps"]["dry_index"] = {"op": "dry_index", "source": "raw", "wet": wet, "dry": dry}
    with pytest.raises(ValidationError):
        Program.model_validate(raw)


def test_dry_index_is_identical_on_replay_and_run_and_rejects_non_counts(tmp_path: Path) -> None:
    site = demo("site")
    site["devices"]["pot"]["values"]["soil"] = 21575
    initialize(tmp_path, Site.model_validate(site))
    raw = demo("program")
    raw["steps"]["dry_index"] = {"op": "dry_index", "source": "raw", "wet": 17000, "dry": 23100}
    raw["steps"]["low"] = {"op": "threshold", "source": "dry_index", "test": "below", "value": 75}
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(raw))["revision"]
        result = fleet.deploy(rev)["facts"]
        assert result["dry_index"]["value"] == 75 and result["low"]["value"] is False
        assert result["dry_index"]["kind"] == "computed" and result["dry_index"]["unit"] == "%"
        for sample in (-1, 21574.9, 65536):
            replay = Replay(revision=rev, readings={"raw": sample, "warmth": 25})
            facts = fleet.replay(replay)["facts"]
            assert facts["dry_index"]["reason"] == "expected_adc_count"
            assert facts["low"]["value"] is None and facts["advice"]["value"] is None
