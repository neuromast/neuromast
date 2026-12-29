"""Both inventory paths and both kinds of board execution enforce the same ESP32 profile."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Program, Site, boards
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Board, Obj, decode
from tests.fleet.test_boards import TARGET, graph, interpreter, script


def board(variant: str | None, mode: str, pin: int, *, scl: int | None = None) -> Obj:
    spec: Obj = {
        "kind": "esp32",
        "port": "/dev/ttyUSB0",
        "uid": TARGET,
        "channels": {"input": {"mode": mode, "pin": pin, "scl_pin": scl}},
    }
    if variant is not None:
        spec["variant"] = variant
    return spec


@pytest.mark.parametrize(
    ("variant", "mode", "valid", "invalid"),
    [
        (None, "adc", 39, 1),
        ("esp32", "digital", 34, 10),
        ("esp32", "adc", 36, 4),
        ("esp32", "dht22", 32, 34),
        ("esp32-c3", "adc", 0, 5),
        ("esp32-c3", "digital", 10, 9),
        ("esp32-c3", "dht22", 6, 18),
        ("esp32-s3", "adc", 10, 11),
        ("esp32-s3", "digital", 21, 19),
        ("esp32-s3", "dht22", 18, 3),
    ],
)
def test_manual_site_enforces_variant_pins(
    variant: str | None, mode: str, valid: int, invalid: int
) -> None:
    def inventory(pin: int) -> Site:
        return Site.model_validate({"version": 1, "devices": {"air": board(variant, mode, pin)}})

    profile = variant or "esp32"
    assert inventory(valid).inventory()["devices"]["air"]["variant"] == profile
    with pytest.raises(ValueError, match=profile):
        inventory(invalid)


@pytest.mark.parametrize(
    ("variant", "sda", "scl", "bad"),
    [("esp32", 21, 22, 39), ("esp32-c3", 4, 5, 8), ("esp32-s3", 8, 9, 20)],
)
def test_both_i2c_lines_need_output_capability(variant: str, sda: int, scl: int, bad: int) -> None:
    Board.model_validate(board(variant, "shtc3", sda, scl=scl))
    for data, clock in ((bad, scl), (sda, bad), (sda, sda)):
        with pytest.raises(ValueError):
            Board.model_validate(board(variant, "shtc3", data, scl=clock))


def test_unsupported_chip_or_variant_on_pico_is_rejected() -> None:
    with pytest.raises(ValueError):
        Board.model_validate(board("esp32-s2", "digital", 4))
    with pytest.raises(ValueError, match="only ESP32"):
        Board.model_validate(board("esp32-s3", "digital", 4) | {"kind": "pico"})


@pytest.mark.parametrize(
    ("banner", "expected"),
    [
        ("Generic ESP32 module with ESP32", "esp32"),
        ("M5Stack ATOM with ESP32-PICO-D4", "esp32"),
        ("ESP32C3 module with ESP32-C3", "esp32-c3"),
        ("Custom board with ESP32-C3FH4", "esp32-c3"),
        ("Generic ESP32S3 module with ESP32-S3", "esp32-s3"),
        ("Custom board with ESP32-S3-FN8", "esp32-s3"),
        ("ESP32-C3 board with ESP32-S2", None),
        ("Unknown with ESP32-S3-extra", None),
        ("ESP32-C3", None),
        ("", None),
    ],
)
def test_identity_uses_only_an_exact_firmware_mcu_suffix(
    tmp_path: Path, banner: str, expected: str | None
) -> None:
    probe = script(boards.PROBE, "esp32").replace("Scripted carrier with ESP32-C3", banner)
    reply = decode(subprocess.check_output([interpreter(), "-c", probe], cwd=tmp_path, timeout=5))
    assert reply == {"uid": TARGET, "platform": "esp32", "variant": expected}


@pytest.mark.parametrize("mode", ["ram", "resident"])
@pytest.mark.parametrize(
    ("banner", "uid"),
    [("ESP32-C3", "decafbad"), ("ESP32-S3", TARGET), ("ESP32", TARGET), ("ESP32-C6", TARGET)],
)
def test_wrong_hardware_never_touches_a_pin_or_creates_a_boot_file(
    tmp_path: Path, mode: str, banner: str, uid: str
) -> None:
    plan = graph("/dev/ttyUSB0", "esp32", mode)
    probe = plan.site.devices["probe"]
    assert isinstance(probe, Board)
    code = plan.scripts["probe"]
    if mode == "resident":
        code = boards.installer(probe, code)
    simulated = (
        script(code, "esp32")
        .replace(f"uid = '{TARGET}'", f"uid = '{uid}'", 1)
        .replace("with ESP32-C3", "with " + banner, 1)
        .replace("self.n=n", "open('pin-used', 'w').close()")
    )
    result = subprocess.run(
        [interpreter(), "-c", simulated], capture_output=True, cwd=tmp_path, timeout=5
    )
    assert result.returncode and b"wrong board" in result.stdout + result.stderr
    assert not list(tmp_path.iterdir())


def test_profile_binds_review_and_returned_evidence(tmp_path: Path) -> None:
    program = Program.model_validate(
        {
            "version": 1,
            "name": "input",
            "interval_s": 5,
            "steps": {"door": {"op": "read", "device": "sensor", "channel": "input"}},
        }
    )
    revisions: set[str] = set()
    for profile in ("esp32", "esp32-c3", "esp32-s3"):
        spec = board(profile, "digital", 4)
        plan = Plan.build(Site.model_validate({"version": 1, "devices": {"sensor": spec}}), program)
        revisions.add(plan.revision)
        sensor = Board.model_validate(spec)
        code = plan.scripts["sensor"]
        source = script(code, "esp32").replace("with ESP32-C3", "with " + profile.upper())
        answer = decode(
            subprocess.check_output([interpreter(), "-c", source], cwd=tmp_path, timeout=5)
        )
        assert answer["variant"] == profile
        with patch.object(boards, "mpremote", return_value=answer):
            assert boards.sample(sensor, code, "sensor", program) == {"door": False}
            del answer["variant"]
            with pytest.raises(ValueError, match="variant"):
                boards.sample(sensor, code, "sensor", program)
    assert len(revisions) == 3
