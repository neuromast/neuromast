"""First-run behavior with scripted metadata and no physical devices."""

import json
import os
import pty
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet, boards, cycle, gpio, peers
from neuromast.fleet.cli import main
from neuromast.fleet.models import Generation, Ollama
from neuromast.fleet.schema import Generate, Model, Obj, Program, Replay

from .test_preflight_host import scripted_host_metadata

TAG = "qwen2.5:1.5b"
PIN = "1a" * 32
UID = "1234abcd"
PI = {"os": "Linux", "pi_zero_2w": True, "jetson": False}
JETSON = {"os": "Linux", "pi_zero_2w": False, "jetson": True}
Command = Callable[..., Obj]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "owner's site"


@pytest.fixture
def cli(home: Path, capsys: pytest.CaptureFixture[str]) -> Command:
    def command(*args: str, code: int = 0) -> Obj:
        status = main(["--home", str(home), *args])
        result = capsys.readouterr()
        assert status == code, result
        if code == 130:
            return {}
        assert bool(result.err) != bool(result.out)
        return json.loads(result.out or result.err)

    return command


@pytest.fixture(autouse=True)
def pi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripted_host_metadata(tmp_path, monkeypatch)
    values = {"memory_available_mib": 120, "uptime_s": 501, "cpu_temperature_c": 37.5}
    monkeypatch.setattr(boards, "host_info", lambda: PI)
    monkeypatch.setattr(cycle, "host_read", values.__getitem__)


@pytest.fixture
def usb() -> Iterator[str]:
    master, slave = pty.openpty()
    try:
        port = os.ttyname(slave)
        info = {"host": JETSON, "candidates": [port], "mpremote": True}
        with patch.object(boards, "discover", return_value=info):
            yield port
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize("thermal", [True, False])
def test_pi_first_use_with_and_without_thermal_sensor(
    home: Path, cli: Command, thermal: bool
) -> None:
    def read(channel: str) -> float:
        if channel == "cpu_temperature_c" and not thermal:
            raise cycle.Unavailable
        return 32.0

    with (
        patch.object(cycle, "host_read", side_effect=read),
        patch.object(boards, "mpremote", side_effect=AssertionError),
        patch.object(gpio, "describe", side_effect=AssertionError),
    ):
        preview = cli("commission", "--host", "pi_zero_2w")
        assert not preview["saved"] and not home.exists()
        assert preview["observed"]["host"]["memory_available_mib"] == 32
        assert preview["replay"]["facts"]["memory"]["value"] == 212
        assert preview["replay"]["outage"] is None
        assert preview["replay"]["facts"]["low_memory"]["value"] is False
        assert all(f["simulated"] for f in preview["replay"]["facts"].values())
        assert ("cpu" in preview["program"]["steps"]) == thermal
        assert ("cpu" in preview["replay"]["readings"]) == thermal
        saved = cli("commission", "--host", "pi_zero_2w", *preview["next_args"])
        rev = saved["revision"]
        assert saved["saved"] and rev == preview["revision"]
        assert set(saved["files"]) == {"site.json", "program.json", "readings.json"}
        assert home.stat().st_mode & 0o777 == 0o700
        assert all(p.stat().st_mode & 0o077 == 0 for p in home.iterdir())
        assert cli(*saved["next_args"])["next"] == "owner_review"
        original = cli("review", rev)
        assert original["approved"] is False
        assert cli("plan", str(home / "program.json"))["revision"] == rev
        assert ("cpu" in cli("replay", rev, str(home / "readings.json"))["facts"]) == thermal
        assert "approval" in cli("deploy", rev, code=1)["error"]
        assert not cli("status")["running"]
        assert cli("approve", rev)["approved"]
        authorized = cli("review", rev)
        assert authorized["approved"] and authorized["state_id"] == original["state_id"]
        event = cli("deploy", rev)
        assert event["state_id"] != authorized["state_id"]
        facts = event["facts"]
        assert facts["low_memory"]["value"] is True and not facts["memory"]["simulated"]
        assert "home" in cli("commission", "--save", code=1)["error"]
        assert cli("status")["active"] == rev


@pytest.mark.parametrize(
    ("samples", "threshold"),
    [(("18000", "28000", "100"), 100), (("50000", "30000", "none"), None)],
)
def test_pico_calibration_is_replayable_and_explicit(
    home: Path, cli: Command, samples: tuple[str, str, str], threshold: int | None
) -> None:
    wet, dry, _ = samples
    with patch.object(boards, "mpremote", side_effect=AssertionError):
        args = [
            "--board",
            "pot",
            "pico",
            "/dev/ttyACM0",
            "1234abcd",
            "--adc",
            "pot",
            "soil",
            "28",
            "--calibrate",
            "soil",
        ]
        args += [*samples, "--above", "soil_dry_index", "75"]
        saved = cli("commission", "--save", *args)
        assert UID not in str(saved) and "/dev/tty" not in str(saved)
        assert saved["supplied"]["calibration"]["soil"]["open_max"] == threshold
        rev = saved["revision"]
        replay = saved["replay"]
        assert set(replay["outage"]["unknown"]) == {"soil", "soil_dry_index", "above_limit"}
        assert "memory" in replay["outage"]["remaining"]
        assert replay["facts"]["soil"]["value"] == int(dry)
        assert replay["facts"]["soil_dry_index"]["value"] == pytest.approx(100.0)
        assert replay["facts"]["above_limit"]["value"] is True
        assert cli("plan", str(home / "program.json"))["revision"] == rev
        lost = cli("replay", rev, str(home / "outage.json"))["facts"]
        assert lost["above_limit"]["value"] is None and lost["uptime"]["state"] == "fresh"
        with Fleet(home) as fleet:

            def facts(value: int) -> Obj:
                inputs = replay["readings"] | {"soil": value}
                return fleet.replay(Replay(revision=rev, readings=inputs))["facts"]

            assert facts(int(wet))["soil_dry_index"]["value"] == pytest.approx(0.0)
            if threshold is not None:
                assert facts(threshold)["soil"]["reason"] == "open_circuit"
                assert facts(threshold + 1)["soil"]["value"] == threshold + 1
            else:
                assert facts(0)["soil"]["value"] == 0


def test_both_boards_and_pinned_jetson_model(cli: Command, home: Path, usb: str) -> None:
    args = [
        "commission",
        "--save",
        "--host",
        "jetson",
        "--identify-dedicated",
        "pot",
        "pico",
        usb,
        "--board",
        "air",
        "esp32-c3",
        "/dev/ttyUSB1",
        "cafebabe",
        "--adc",
        "pot",
        "soil",
        "26",
        "--calibrate",
        "soil",
        "14000",
        "30000",
        "40",
        "--dht22",
        "air",
        "room",
        "4",
        "--above",
        "soil_dry_index",
        "68",
        "--model",
        TAG,
        "sha256:" + PIN,
    ]
    with (
        patch.object(boards, "host_info", return_value=JETSON),
        patch.object(boards, "mpremote", return_value={"platform": "rp2", "uid": UID}) as probe,
        patch.object(Ollama, "verify", side_effect=AssertionError),
        patch.object(boards, "sample", side_effect=AssertionError),
    ):
        result = cli(*args)
        probe.assert_called_once_with(usb, boards.PROBE)
        assert result["observed"]["uid"] == ["pot"]
        assert result["supplied"]["uid"] == ["air"]
        assert all(text not in str(result) for text in (UID, "cafebabe", usb))
        assert result["program"]["steps"]["summary"]["inputs"] == ["above_limit"]
        assert result["replay"]["facts"]["summary"]["reason"] == "not_run_in_replay"
        assert result["replay"]["facts"]["room_humidity"]["value"] == 51
        assert result["inventory"]["devices"]["host"]["models"]["local"]["allow_pull"] is False
        rev = result["revision"]
        review = cli("review", rev)
        assert review["site"]["devices"]["pot"]["uid"] == UID
        assert not review["approved"] and set(review["board_programs"]) == {"pot", "air"}
        assert "approval" in cli("deploy", rev, code=1)["error"]

    def generate(model: Model, step: Generate, facts: Obj) -> Generation:
        assert model.sha256 == PIN and step.inputs == ["above_limit"]
        return Generation("inspect" if facts["above_limit"]["value"] else "wait", 100)

    with (
        patch.object(boards, "host_info", return_value=JETSON),
        patch.object(Ollama, "verify"),
        patch.object(Ollama, "generate", side_effect=generate) as model,
        patch.object(
            boards,
            "sample",
            return_value={"soil": 28000, "room_temperature": 19, "room_humidity": 42},
        ),
    ):
        cli("approve", rev)
        first = cli("deploy", rev)
        assert first["outcome"] == "ok" and first["facts"]["summary"]["value"] == "inspect"
        assert model.call_count == 3 and all(check["passed"] for check in first["checks"])
        assert cli("status")["health"] == "healthy"
        assert not cli("stop")["running"]
        assert (home / "outage.json").is_file()


def test_jetson_peer_outage_and_managed_runtime_are_rehearsed_offline(cli: Command) -> None:
    source = "sha256:" + "5c" * 32
    args = [
        "commission",
        "--host",
        "jetson",
        "--save",
        "--board",
        "esp",
        "esp32",
        "/dev/ttyUSB0",
        UID,
        "--shtc3",
        "esp",
        "air",
        "21",
        "22",
        "--peer",
        "soil",
        "nm-pi",
        "/private/ssh",
        source,
        "soil_dry_index",
        "--peer",
        "pico",
        "nm-pi",
        "/private/ssh",
        source,
        "raw",
        "--above",
        "soil",
        "80",
        "--model",
        TAG,
        PIN,
        "--allow-pull",
        "--require-gpu",
        "--ollama-port",
        "12434",
        "--managed-ollama",
        "/private/ollama",
        "3f" * 32,
        "/private/cache",
    ]
    with (
        patch.object(boards, "host_info", return_value=JETSON),
        patch.object(boards, "mpremote", side_effect=AssertionError),
        patch.object(peers, "fetch", side_effect=AssertionError),
        patch.object(Ollama, "verify", side_effect=AssertionError),
        patch.object(Ollama, "tags", side_effect=AssertionError),
    ):
        result = cli(*args)
        assert "/private" not in str(result)
        outage = result["replay"]["outage"]
        assert outage["missing_device"] == "peer0"
        assert {"soil", "pico", "above_limit"} <= set(outage["unknown"])
        assert {"air_temperature", "air_humidity"} <= set(outage["remaining"])
        assert result["replay"]["facts"]["above_limit"]["value"] is True
        review = cli("review", result["revision"])
        assert review["site"]["devices"]["peer0"]["revision"] == source
        host = review["site"]["devices"]["host"]
        assert host["models"]["local"]["require_gpu"] and host["models"]["local"]["allow_pull"]
        assert host["managed_ollama"]["models_dir"] == "/private/cache"
        assert host["managed_ollama"]["digest"] == "sha256:" + "3f" * 32


def test_gpio_uses_metadata_only_and_rejects_busy_lines(cli: Command) -> None:
    line = {"offset": 0, "line_name": "GPIO0", "used": False, "direction": "input"}
    info = {"label": "pinctrl-test", "lines": [line]}
    args = ["commission", "--save", "--gpio", "door", "/dev/gpiochip0", "0", "GPIO0", "low"]
    with (
        patch.object(gpio, "describe", return_value=info),
        patch.object(gpio, "sample", side_effect=AssertionError),
    ):
        line["used"] = True
        assert "unused" in cli(*args, code=1)["error"]
        line["used"] = False
        result = cli(*args)
        assert result["observed"]["gpio_inputs"] == ["door"]
        assert result["replay"]["facts"]["door"]["value"] is True
        review = cli("review", result["revision"])
        channel = review["site"]["devices"]["gpiochip0"]["channels"]["door"]
        assert channel["active_low"] and channel["line_name"] == "GPIO0"


@pytest.mark.parametrize(
    "invalid",
    [
        "--adc probe soil 25",
        "--digital probe x 25",
        "--dht22 missing air 6",
        "--adc probe soil 28 --digital probe button 28",
        "--shtc3 probe air 4 4",
        "--adc probe soil 28 --calibrate soil 35 35 none",
        "--adc probe soil 28 --calibrate soil 100 200 100",
        "--digital probe soil 10 --calibrate soil 18 60 none",
        "--adc probe soil 28 --above soil nan",
        "--digital probe x 4 --above x 11",
        "--digital probe memory 7",
        "--digital probe x 9 --host pi_zero_2w",
        "--digital probe x 9 --board probe pico /dev/ttyACM0 0123abcd",
        "--digital probe x 9 --model invalid invalid",
        "--digital probe x 9 --require-gpu",
        "--digital probe x 9 --interval 2",
        "--gpio button /dev/ttyACM0 4 G4 high",
        "--digital probe x 9 --peer value pi /private/config invalid ref",
        "--board air esp32-c3 /dev/ttyUSB1 abababab --dht22 air heat 9 --digital probe x 9",
        "--board air esp32 /dev/ttyUSB1 abababab --shtc3 air heat 12 2 --digital probe x 9",
        "--board air esp32-s3 /dev/ttyUSB1 abababab --adc air temp 17 --digital probe x 9",
        "--board air pico /dev/ttyUSB1 00000000 --digital air q 17 --digital probe x 9",
        "--board air other /dev/ttyUSB1 11111111 --digital air q 17 --digital probe x 9",
        "--board air esp32 /dev/../tmp/serial 11111111 --digital air q 17 --digital probe x 9",
        "",
    ],
)
def test_validate_before_any_repl_or_save(cli: Command, home: Path, usb: str, invalid: str) -> None:
    with patch.object(boards, "mpremote", side_effect=AssertionError):
        report = cli(
            "commission",
            "--identify-dedicated",
            "probe",
            "pico",
            usb,
            "--save",
            *invalid.split(),
            code=1,
        )
    assert report["error"] and not home.exists()


@pytest.mark.parametrize(
    "reply",
    [
        {"platform": "esp32", "uid": UID},
        {"platform": "rp2", "uid": "not-an-id"},
        {"platform": "rp2", "uid": "00000000"},
    ],
)
def test_wrong_or_missing_identity_never_saved(
    cli: Command, usb: str, home: Path, reply: Obj
) -> None:
    with patch.object(boards, "mpremote", return_value=reply):
        cli(
            "commission",
            "--identify-dedicated",
            "probe",
            "pico",
            usb,
            "--save",
            "--adc",
            "probe",
            "soil",
            "26",
            code=1,
        )
    assert not home.exists()


@pytest.mark.parametrize(
    "kind", ["owner_file", "home_file", "symlink", "broken_link", "public", "bad_parent"]
)
def test_existing_or_invalid_home_never_probes_or_overwrites(
    home: Path, cli: Command, usb: str, kind: str
) -> None:
    target = home.parent / "existing"
    target.mkdir(mode=0o700)
    if kind == "owner_file":
        home.mkdir(mode=0o700)
        (home / "site.json").write_text("mine")
    elif kind == "home_file":
        home.write_text("mine")
    elif kind == "symlink":
        home.symlink_to(target)
    elif kind == "broken_link":
        home.symlink_to(target / "missing")
    elif kind == "public":
        home.mkdir()
        home.chmod(0o755)
    else:
        alias = target / "nested"
        alias.symlink_to(target)
        assert main(["--home", str(alias / "site"), "commission", "--save"]) == 1
        assert not (target / "site").exists()
        return
    with patch.object(boards, "mpremote", side_effect=AssertionError):
        cli(
            "commission",
            "--save",
            "--identify-dedicated",
            "probe",
            "pico",
            usb,
            "--digital",
            "probe",
            "input",
            "3",
            code=1,
        )
    assert not any(target.iterdir())
    if kind in ("owner_file", "home_file"):
        assert (home / "site.json" if home.is_dir() else home).read_text() == "mine"


def test_interruption_and_concurrent_creation_preserve_the_destination(
    home: Path, cli: Command
) -> None:
    home.mkdir(mode=0o700)
    with patch.object(Fleet, "plan", side_effect=KeyboardInterrupt):
        cli("commission", "--save", code=130)
    assert not any(home.iterdir())
    assert not list(home.parent.glob(".nm-stage-*"))

    original = Fleet.plan

    def raced(fleet: Fleet, program: Program) -> Obj:
        result = original(fleet, program)
        (home / "owner").write_text("preserve me")
        return result

    with patch.object(Fleet, "plan", raced):
        assert "home" in cli("commission", "--save", code=1)["error"]
    assert (home / "owner").read_text() == "preserve me"
    assert not (home / "fleet.sqlite").exists()
    assert not list(home.parent.glob(".nm-stage-*"))


@pytest.mark.parametrize("reported", [None, "esp32", "esp32-s3", "esp32-c6", ["esp32-c3"]])
def test_unknown_or_conflicting_firmware_does_not_commission(
    cli: Command, usb: str, home: Path, reported: object
) -> None:
    answer = {"platform": "esp32", "uid": UID, "variant": reported, "private": "/owner/private"}
    with patch.object(boards, "mpremote", return_value=answer) as remote:
        report = cli(
            "commission",
            "--save",
            "--identify-dedicated",
            "room",
            "esp32-c3",
            usb,
            "--digital",
            "room",
            "door",
            "4",
            code=1,
        )
        remote.assert_called_once_with(usb, boards.PROBE)
    assert "image" in report["error"]
    assert "/owner/private" not in str(report)
    assert not home.exists()


def test_identify_reports_only_validated_identity_and_commission_persists_variant(
    cli: Command, usb: str, home: Path
) -> None:
    identity = {"platform": "esp32", "uid": UID, "variant": "esp32-s3"}
    with patch.object(boards, "mpremote", return_value=identity | {"untrusted": "hidden"}):
        assert cli("identify", "--port", usb) == identity
        result = cli(
            "commission",
            "--save",
            "--identify-dedicated",
            "room",
            "esp32-s3",
            usb,
            "--shtc3",
            "room",
            "air",
            "8",
            "9",
        )
    assert result["observed"]["variants"] == {"room": "esp32-s3"}
    assert UID not in str(result) and "hidden" not in str(result)
    assert json.loads((home / "site.json").read_text())["devices"]["room"]["variant"] == "esp32-s3"


@pytest.mark.parametrize(
    ("kind", "unit", "sample", "wrong"),
    [
        ("number", "Cel", 21.5, False),
        ("boolean", "none", True, 1.0),
        ("text", "none", "ready", True),
    ],
)
def test_custom_sensor_replay_uses_the_same_type_check_without_starting_a_process(
    home: Path,
    cli: Command,
    kind: str,
    unit: str,
    sample: object,
    wrong: object,
) -> None:
    import sys

    from neuromast.contract.canonical import digest

    worker = home.parent / "sensor"
    marker = home.parent / "started"
    worker.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        "assert json.load(sys.stdin) == {'version': 1, 'inputs': {}}\n"
        f"open({str(marker)!r}, 'a').close()\n"
        f"print(json.dumps({{'value': {sample!r}}}))\n"
    )
    worker.chmod(0o700)
    args = ["--sensor", "probe", str(worker), digest(worker.read_bytes()), kind, unit]
    if kind == "number":
        args += ["--above", "probe", "20"]
    preview = cli("commission", *args)
    assert str(worker) not in json.dumps(preview)
    assert not marker.exists() and not home.exists()
    saved = cli("commission", "--save", *args)
    revision = saved["revision"]
    assert preview["revision"] == revision
    rehearsal = saved["replay"]
    fact = rehearsal["facts"]["probe"]
    assert fact["kind"] == "measured" and fact["value"] == sample and fact["simulated"]
    assert fact.get("unit") == (unit if kind == "number" else None)
    assert rehearsal["outage"]["missing_device"] == "probe"
    assert "probe" in rehearsal["outage"]["unknown"]
    assert "memory" in rehearsal["outage"]["remaining"]
    if kind == "number":
        assert "above_limit" in rehearsal["outage"]["unknown"]
    assert cli("preflight", revision)["next"] == "owner_review"
    assert "approval" in cli("deploy", revision, code=1)["error"]
    assert cli("replay", revision, str(home / "outage.json"))["facts"]["probe"]["value"] is None
    with Fleet(home) as fleet:
        readings = rehearsal["readings"]
        invalid = fleet.replay(Replay(revision=revision, readings=readings | {"probe": wrong}))
        assert invalid["facts"]["probe"]["reason"] == f"expected_{kind}_sample"
        del readings["probe"]
        skipped = fleet.replay(Replay(revision=revision, readings=readings))
        assert skipped["facts"]["probe"]["reason"] == "not_run_in_replay"
    assert not marker.exists()
    cli("approve", revision)
    live = cli("deploy", revision)["facts"]["probe"]
    assert marker.exists() and live["kind"] == "measured" and live["value"] == sample
    assert live.get("unit") == fact.get("unit") and live["adapter"] == args[3]
    assert cli("stop")["running"] is False


def test_custom_sensor_requires_a_matching_pin_and_numeric_unit(home: Path, cli: Command) -> None:
    from neuromast.contract.canonical import digest

    worker = home.parent / "sensor"
    worker.write_text("#!/bin/sh\nexit 1\n")
    worker.chmod(0o700)
    args = ["commission", "--save", "--sensor", "probe", str(worker)]
    mismatch = cli(*args, PIN, "number", "Cel", code=1)
    assert "digest" in mismatch["error"]
    for kind, unit in [("text", "Cel"), ("number", "x\n"), ("unsupported", "none")]:
        assert "error" in cli(*args, digest(worker.read_bytes()), kind, unit, code=1)
    assert not home.exists()


@pytest.mark.parametrize(("wet", "dry"), [(17000, 23100), (23100, 17000), (65535, 65531)])
def test_calibrated_threshold_changes_only_past_boundary(
    cli: Command, home: Path, wet: int, dry: int
) -> None:
    result = cli(
        "commission",
        "--save",
        "--board",
        "pot",
        "pico",
        "/dev/ttyACM0",
        UID,
        "--adc",
        "pot",
        "soil",
        "28",
        "--calibrate",
        "soil",
        str(wet),
        str(dry),
        "none",
        "--above",
        "soil_dry_index",
        "75",
    )
    raw = wet + 3 * (dry - wet) // 4
    toward_dry = 1 if dry > wet else -1
    with Fleet(home) as fleet:
        for delta in (-1, 0, 1):
            readings = result["replay"]["readings"] | {"soil": raw + delta * toward_dry}
            facts = fleet.replay(Replay(revision=result["revision"], readings=readings))["facts"]
            assert facts["above_limit"]["value"] is (delta > 0)
            if delta == 0:
                assert facts["soil_dry_index"]["value"] == 75
