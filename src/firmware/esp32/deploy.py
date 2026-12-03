"""Build a local ESP32 bundle and print copy commands for the owner's session."""

import argparse
import hashlib
import json
import shlex
import shutil
from pathlib import Path

from firmware.esp32.boards import PROFILES
from firmware.esp32.limits import ACTUATION, LAMP, LAMP_MAX_ON_MS

SOURCE = Path(__file__).resolve().parents[2]
FIRMWARE = SOURCE / "firmware" / "esp32"
TITLES = {
    "c3-button-led": "ESP32-C3 dry bench LED",
    "room-sensor": "ESP32-C3 die temperature and door contact",
    "cyberbrick-core": "CyberBrick core button and light",
}


def manifest_for(profile: str) -> bytes:
    """Describe only the measured inputs and light present on this profile."""
    if profile not in PROFILES:
        raise ValueError("unknown ESP32 profile")
    manifest: dict[str, object] = {
        "title": TITLES[profile],
        "version": {"model": f"nm-{profile}@0.1.0"},
    }
    if profile == "room-sensor":
        measured: dict[str, object] = {
            "readOnly": True,
            "nm:type": "measure",
            "nm:kind": "measured",
            "nm:fresh": {"period_s": 2, "max_age_s": 4},
        }
        manifest["properties"] = {
            "temperature": measured | {"type": "number", "unit": "Cel"},
            "contact": measured
            | {"nm:type": "state", "type": "string", "enum": ["open", "closed"]},
        }
    else:
        manifest["properties"] = {
            "button": {
                "type": "boolean",
                "readOnly": True,
                "nm:type": "state",
                "nm:kind": "measured",
                "nm:fresh": {"period_s": 0.25, "max_age_s": 1},
            },
        }
        manifest["actions"] = {
            "lamp": {
                "nm:type": "pulse",
                "nm:limits": LAMP,
                "nm:safe": "off",
                "nm:done": "self_ending",
                "nm:stop": ACTUATION,
                "nm:interlocks": ["local_stop", "owner_enable"],
                "input": {
                    "type": "object",
                    "required": ["for_ms"],
                    "properties": {
                        "for_ms": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": LAMP_MAX_ON_MS,
                            "unit": "ms",
                        }
                    },
                },
            },
        }
    return (json.dumps(manifest, separators=(",", ":")) + "\n").encode()


def build_bundle(output: Path, profile: str) -> str:
    """Put the shared core and the selected board configuration in a new directory."""
    manifest = manifest_for(profile)
    output.mkdir(parents=True)
    (output / "manifest.json").write_bytes(manifest)
    for name in ("firmware", "firmware/esp32", "neuromast", "neuromast/node"):
        package = output / name
        package.mkdir()
        (package / "__init__.py").write_bytes(b"")
    for source, target in (
        (FIRMWARE / "main.py", "main.py"),
        (FIRMWARE / "boards.py", "firmware/esp32/boards.py"),
        (FIRMWARE / "limits.py", "firmware/esp32/limits.py"),
        (SOURCE / "neuromast/node/core.py", "neuromast/node/core.py"),
    ):
        shutil.copyfile(source, output / target)
    config = {"board": profile}
    fingerprints = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }
    content = json.dumps([config, fingerprints], sort_keys=True, separators=(",", ":")).encode()
    config["fw"] = digest = "sha256:" + hashlib.sha256(content).hexdigest()
    (output / "esp32-build.json").write_text(json.dumps(config) + "\n", encoding="utf-8")
    return digest


def main() -> None:
    """Print commands only, with the main entry copied last."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("output", type=Path, help="new local directory for the assembled bundle")
    parser.add_argument("--port", required=True, help="mpremote connect selector")
    args = parser.parse_args()
    output = args.output.resolve()
    try:
        build_bundle(output, args.profile)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    command = ["mpremote", "connect", args.port]
    for operation in (
        ["fs", "cp", "-r", str(output / "firmware"), str(output / "neuromast"), ":/"],
        ["fs", "cp", str(output / "manifest.json"), str(output / "esp32-build.json"), ":/"],
        ["fs", "cp", str(output / "main.py"), ":/main.py"],
        ["reset"],
    ):
        print(shlex.join(command + operation))


if __name__ == "__main__":
    main()
