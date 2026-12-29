"""The Zero 2 W as a Linux host and a revision-pinned source for a second installation."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from neuromast.fleet import (
    Fleet,
    Program,
    Site,
    boards,
    cli,
    cycle,
    freshness,
    initialize,
    peers,
    runtime,
)
from neuromast.fleet.cli import main
from neuromast.fleet.schema import Obj, Peer, Replay, decode
from neuromast.gateway.times import iso, parse_iso, system_clock

from .test_preflight_host import scripted_host_metadata
from .test_runtime import candidate, demo, setup

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "fleet"


def example(setup: str, kind: str) -> Obj:
    return decode((EXAMPLES / f"{setup}-{kind}.json").read_bytes())


@pytest.mark.parametrize(
    ("model", "matched"),
    [
        ("Raspberry Pi Zero 2 W Rev 1.0", True),
        ("Raspberry Pi Zero 2W Rev 1.1", True),
        ("Raspberry Pi Zero W Rev 1.1", False),
        ("Raspberry Pi 2 Model B Rev 1.2", False),
        ("Raspberry Pi Pico 2 W", False),
        ("NVIDIA Jetson Orin Nano", False),
    ],
)
def test_zero_2w_is_a_distinct_linux_host(model: str, matched: bool) -> None:
    with patch.object(boards, "Path") as path:
        path.return_value.is_file.return_value = True
        path.return_value.read_bytes.return_value = model.encode() + b"\x00"
        path.home.return_value = Path.home()
        result = boards.host_info()
        assert result["pi_zero_2w"] is matched and result["model"] == model


def test_cpu_metric_needs_a_labelled_zone(tmp_path: Path) -> None:
    battery = tmp_path / "thermal_zone0"
    battery.mkdir()
    (battery / "type").write_text("battery")
    (battery / "temp").write_text("29000")
    with pytest.raises(cycle.Unavailable):
        cycle.cpu_temperature(tmp_path)
    cpu = tmp_path / "thermal_zone1"
    cpu.mkdir()
    (cpu / "type").write_text("cpu-thermal\n")
    (cpu / "temp").write_text("41500\n")
    assert cycle.cpu_temperature(tmp_path) == 41.5
    (cpu / "temp").write_text("-270000")
    with pytest.raises(cycle.Unavailable):
        cycle.cpu_temperature(tmp_path)


def test_wrong_host_refused_before_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    initialize(tmp_path, Site.model_validate(example("pi-zero", "site")))
    monkeypatch.setattr(boards, "host_info", lambda: {"pi_zero_2w": False})

    def forbidden(name: str) -> float:
        pytest.fail(f"wrong host sampled for {name}")

    monkeypatch.setattr(cycle, "host_read", forbidden)
    with Fleet(tmp_path) as fleet:
        revision = fleet.plan(Program.model_validate(example("pi-zero", "program")))["revision"]
        assert fleet.preflight(revision)["next"] == "resolve_checks"
        fleet.authorize(revision, approve=True)
        assert fleet.deploy(revision)["reason"] == "run_on_registered_pi_zero_2w"
        assert not fleet.status()["running"]


@pytest.fixture
def pi_clock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    initialize(tmp_path, Site.model_validate(example("pi-zero", "site")))
    scripted_host_metadata(tmp_path, monkeypatch)
    clock = Mock(return_value=parse_iso("2026-01-15T12:00:00Z"))
    for module in (runtime, cycle, cli):
        monkeypatch.setattr(module, "system_clock", clock)
    monkeypatch.setattr(freshness, "elapsed_ms", lambda: 0)
    monkeypatch.setattr(boards, "host_info", lambda: {"pi_zero_2w": True})
    return clock


def test_pi_clock_step_cancels_activation_after_first_read(tmp_path: Path, pi_clock: Mock) -> None:
    started = pi_clock.return_value

    def rewind(channel: str) -> int:
        pi_clock.return_value = started - 1_000
        return 32

    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", side_effect=rewind) as read:
        revision = fleet.plan(Program.model_validate(example("pi-zero", "program")))["revision"]
        fleet.authorize(revision, approve=True)
        assert fleet.deploy(revision)["outcome"] == "cancelled"
        read.assert_called_once()
        assert fleet.db.execute("SELECT last_io FROM slot").fetchone()[0] == started
        status = fleet.status()
        assert status["active"] is None and not status["clock_ready"]


def test_pi_future_io_invalidates_cached_and_shared_facts(tmp_path: Path, pi_clock: Mock) -> None:
    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", return_value=32):
        revision = fleet.plan(Program.model_validate(example("pi-zero", "program")))["revision"]
        fleet.authorize(revision, approve=True)
        assert fleet.deploy(revision)["outcome"] == "ok"
        pi_clock.return_value += 15_000
        assert fleet.status()["last"]["facts"]["cpu"]["state"] == "fresh"
        # A later attempt recorded I/O without replacing the active result.
        fleet.db.execute("UPDATE slot SET last_io=?", (pi_clock.return_value + 1_000,))
        fleet.db.commit()
        status = fleet.status()
        assert not status["clock_ready"] and parse_iso(status["last_at"]) < pi_clock.return_value
        shared = peers.export(status, revision, ["cpu"])
        for fact in (status["last"]["facts"]["cpu"], shared["facts"]["cpu"]):
            assert fact["state"] == "unknown" and fact["value"] is None


def test_pi_watch_waits_for_clock_sync_after_reboot(
    tmp_path: Path,
    pi_clock: Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    program = example("pi-zero", "program")
    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", return_value=32):
        previous = fleet.plan(Program.model_validate(program))["revision"]
        fleet.authorize(previous, approve=True)
        assert fleet.deploy(previous)["outcome"] == "ok"
        pi_clock.return_value += 60_000
        revision = fleet.plan(Program.model_validate(program | {"name": "station"}))["revision"]
        fleet.authorize(revision, approve=True)
        assert fleet.deploy(revision)["outcome"] == "ok"

    last = pi_clock.return_value
    pi_clock.return_value = last - 180_000
    with Fleet(tmp_path) as fleet, patch.object(cycle, "host_read", return_value=33) as read:
        status = fleet.status()
        assert status["running"] and status["enabled"]
        assert not status["clock_ready"] and status["next"] == "synchronize_host_clock"
        cpu = status["last"]["facts"]["cpu"]
        assert cpu["state"] == "unknown" and cpu["value"] is None
        preflight = fleet.preflight(revision)
        assert preflight["next"] == "resolve_checks"
        assert [c["dependency"] for c in preflight["checks"] if not c["ok"]] == ["clock"]
        for operation, target in (
            (fleet.run, revision),
            (fleet.deploy, revision),
            (fleet.deploy, previous),
            (fleet.rollback, previous),
        ):
            with pytest.raises(ValueError, match="synchronize the host clock"):
                operation(target)

        # Another blocked poll, then a corrected clock before and at the next due time.
        offsets = iter([-120_000, 15_000, 60_000])

        def advance(delay: int) -> None:
            if pi_clock.return_value == last + 60_000:
                raise KeyboardInterrupt
            read.assert_not_called()
            pi_clock.return_value = last + next(offsets)

        monkeypatch.setattr(cli.time, "sleep", advance)
        with fleet.supervisor(), pytest.raises(KeyboardInterrupt):
            cli.watch(fleet)
        output = capsys.readouterr()
        assert output.err.count("synchronize the host clock") == 1
        assert json.loads(output.out)["action"] == "run"
        resumed = fleet.status()
        assert resumed["clock_ready"] and resumed["active"] == revision
        assert resumed["last"]["facts"]["cpu"]["value"] == 33
        assert resumed["last_at"] == iso(last + 60_000)
        assert fleet.preflight(revision)["next"] == "deploy"


@pytest.mark.parametrize("name", ["pi-zero", "pi-pico", "pi-jetson"])
def test_station_examples_rehearse_offline(name: str, tmp_path: Path) -> None:
    initialize(tmp_path, Site.model_validate(example(name, "site")))
    with Fleet(tmp_path) as fleet:
        plan = fleet.plan(Program.model_validate(example(name, "program")))
        assert plan["next"] == "owner_review"
        readings = example(name, "readings")
        request = Replay(revision=plan["revision"], readings=readings)
        facts = fleet.replay(request)["facts"]
        assert all(fact["simulated"] for fact in facts.values())
        if name == "pi-zero":
            assert facts["cpu"]["unit"] == "Cel" and facts["low_memory"]["value"] is False
        elif name == "pi-pico":
            assert facts["check_probe"]["value"] and facts["dry_index"]["value"] == 98
        else:
            assert facts["advice"]["value"] == "inspect_pot"
            assert facts["summary"]["state"] == "unknown"
        assert not fleet.status()["running"]


def test_snapshot_only_exports_named_active_facts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        cmd = ["--home", str(tmp_path), "snapshot", rev, "dry_index"]
        assert main(cmd) == 1
        capsys.readouterr()
        fleet.deploy(rev)
        assert main(cmd) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["revision"] == rev and list(out["facts"]) == ["dry_index"]
        assert out["facts"]["dry_index"]["value"] == 98
        assert "inputs" not in out["facts"]["dry_index"]
        assert main([*cmd, "no_such_step"]) == 1
        fleet.authorize(rev, approve=False)
        assert main(cmd) == 1


def receiver(tmp_path: Path, revision: str) -> Program:
    config = tmp_path / "peer.conf"
    config.write_text("Host nm-sensor\n")
    config.chmod(0o600)
    site = demo("site")
    site["devices"]["remote"] = {
        "kind": "peer",
        "ssh_alias": "nm-sensor",
        "ssh_config": str(config),
        "revision": revision,
        "channels": {"index": "dry_index", "air": "warmth"},
    }
    initialize(tmp_path, Site.model_validate(site))
    raw = demo("program")
    raw["steps"]["dry_index"] = {"op": "read", "device": "remote", "channel": "index"}
    raw["steps"]["warmth"] = {"op": "read", "device": "remote", "channel": "air"}
    return Program.model_validate(raw)


@pytest.mark.parametrize(
    "fault", ["revision", "expired", "future", "broken", "unknown", "unknown_long_ttl"]
)
def test_two_fleets_preserve_freshness_and_keep_independent_paths(
    fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    station = tmp_path / "station"
    setup(station)
    with Fleet(station) as pi:
        rev = pi.plan(candidate())["revision"]
        pi.deploy(rev)
        report = peers.export(pi.status(), rev, ["dry_index", "warmth"])
    program = receiver(tmp_path, rev)
    commands: list[list[str]] = []

    def fetch(argv: list[str], payload: bytes, *, timeout: int) -> bytes:
        assert not payload and timeout == 30
        commands.append(argv)
        return json.dumps(report).encode()

    def ssh(name: str, *, path: str) -> str:
        assert name == "ssh" and path == "/usr/bin:/bin"
        return "/usr/bin/ssh"

    monkeypatch.setattr(peers.shutil, "which", ssh)
    monkeypatch.setattr(peers.process, "exchange", fetch)
    with Fleet(tmp_path) as jetson:
        assert "peer.conf" not in str(jetson.site().inventory())
        revision = jetson.plan(program)["revision"]
        assert jetson.preflight(revision)["next"] == "owner_review"
        assert not commands
        jetson.authorize(revision, approve=True)
        first = jetson.deploy(revision)
        assert first["outcome"] == "ok" and len(commands) == 1
        assert commands[0][-2:] == ["nm-sensor", "neuromast-snapshot"]
        assert "-oStrictHostKeyChecking=yes" in commands[0]
        facts = first["facts"]
        assert facts["dry_index"]["kind"] == "computed"
        assert facts["dry_index"]["peer_revision"] == rev
        assert facts["dry_index"]["observed"] == report["facts"]["dry_index"]["observed"]
        assert parse_iso(facts["advice"]["valid_until"]) <= parse_iso(
            facts["dry_index"]["valid_until"]
        )
        assert facts["advice"]["simulated"] and facts["advice"]["value"] == "inspect_pot"
        if fault == "revision":
            report["revision"] = "sha256:" + "9" * 64
        elif fault == "broken":
            report.clear()
        elif fault in ("unknown", "unknown_long_ttl"):
            # The Pi has already aged this reading before the Jetson polls it.
            observed = system_clock() - 180_000
            report["facts"]["dry_index"].update(
                value=None,
                state="unknown",
                observed=iso(observed),
                valid_until=iso(observed + (30_000 if fault == "unknown" else 120_000)),
            )
        elif fault == "expired":
            report["facts"]["dry_index"]["valid_until"] = iso(system_clock() - 1)
        else:
            report["facts"]["dry_index"]["observed"] = iso(system_clock() + 30000)
        jetson.db.execute("UPDATE slot SET last_io=0")
        jetson.db.commit()
        degraded = jetson.run(revision)
        assert degraded["outcome"] == "degraded" and len(commands) == 2
        assert degraded["facts"]["dry_index"]["value"] is None
        assert degraded["facts"]["advice"]["value"] is None
        assert degraded["facts"]["raw"]["state"] == "fresh"
        if fault in ("expired", "future", "unknown", "unknown_long_ttl"):
            assert degraded["facts"]["warmth"]["state"] == "fresh"
        if fault in ("unknown", "unknown_long_ttl"):
            original = report["facts"]["dry_index"]
            received = degraded["facts"]["dry_index"]
            assert received["reason"] == "peer_fact_not_fresh"
            assert received["kind"] == "computed" and received["simulated"]
            assert received["unit"] == "%"
            assert received["observed"] == original["observed"]
            assert parse_iso(received["valid_until"]) == min(
                parse_iso(original["valid_until"]),
                parse_iso(original["observed"]) + program.max_age_s * 1000,
            )


def test_peer_requires_owner_specific_bindings(tmp_path: Path) -> None:
    config = tmp_path / "shared"
    config.write_text("Host nm-sensor\n")
    config.chmod(0o644)
    data = example("pi-jetson", "site")["devices"]["satellite"]
    data["ssh_config"] = str(config)
    with pytest.raises((ValueError, PermissionError)):
        peers.ssh_client(Peer.model_validate(data))
    with pytest.raises(ValueError):
        Peer.model_validate(data | {"ssh_alias": "not an alias"})


def test_offline_two_site_walkthrough() -> None:
    import subprocess
    import sys

    text = subprocess.check_output(
        [sys.executable, str(EXAMPLES / "rehearse_pi.py")], text=True, timeout=30
    )
    assert text == (EXAMPLES / "rehearsal.txt").read_text()
    assert "inspect_pot" in text and "Classifier unknown" in text


@pytest.mark.parametrize("size", [512, 513, 4096])
def test_peer_summary_limits_do_not_lose_temperature(size: int) -> None:
    revision = "sha256:" + "e" * 64
    now = system_clock()
    metadata = {
        "state": "fresh",
        "observed": iso(now),
        "valid_until": iso(now + 30000),
        "simulated": True,
    }
    facts = {
        "summary": metadata | {"kind": "inferred", "value": "X" * size},
        "temperature": metadata | {"kind": "measured", "value": 19.5, "unit": "Cel"},
    }
    status = {"running": True, "enabled": True, "active": revision, "last": {"facts": facts}}
    snapshot = peers.export(status, revision, ["summary", "temperature"])
    shared = peers.Snapshot.model_validate(snapshot).facts
    assert shared["temperature"].state == "fresh" and shared["temperature"].value == 19.5
    assert facts["summary"]["state"] == "fresh"
    if size == 512:
        assert shared["summary"].state == "fresh" and shared["summary"].value == "X" * size
    else:
        assert shared["summary"].state == "unknown" and shared["summary"].value is None
        assert "X" not in str(snapshot)


def test_full_unicode_snapshot_fits_the_peer_wire(
    tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    # Every supplementary code point takes 12 bytes when escaped as surrogate pairs.
    value = "\U0001f331" * 512
    site = demo("site")
    site["devices"]["pot"]["values"]["soil"] = value
    initialize(tmp_path, Site.model_validate(site))
    program = demo("program")
    names = [f"sensor{n}" for n in range(32)]
    program["steps"] = {name: program["steps"]["raw"] for name in names}
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(program))["revision"]
        assert fleet.deploy(rev)["outcome"] == "ok"
    assert main(["--home", str(tmp_path), "snapshot", rev, *names]) == 0
    payload = capsysbinary.readouterr().out
    assert len(payload) <= 131072
    assert all(
        f.value == value for f in peers.Snapshot.model_validate(decode(payload)).facts.values()
    )
