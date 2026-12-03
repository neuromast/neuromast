"""Assemble the room-sensor bundle with TCP support and print copy commands."""

import argparse
import json
import shlex
import shutil
from pathlib import Path

from firmware.esp32.deploy import FIRMWARE, build_bundle
from neuromast.contract.canonical import digest


def build(output: Path) -> str:
    serial_fw = build_bundle(output, "room-sensor")
    package = output / "firmware/esp32"
    entry = output / "main.py"
    entry.rename(package / "main.py")
    entry.write_text("from firmware.esp32.main import run\n\nrun()\n", encoding="utf-8")
    adapter = package / "net.py"
    shutil.copyfile(FIRMWARE / "net.py", adapter)
    fw = digest(serial_fw.encode() + b"\n" + entry.read_bytes() + b"\n" + adapter.read_bytes())
    config = output / "esp32-build.json"
    config.write_text(json.dumps({"board": "room-sensor", "fw": fw}) + "\n", encoding="utf-8")
    return fw


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new local directory for the bundle")
    parser.add_argument("--port", required=True, help="mpremote connect selector")
    args = parser.parse_args()
    output = args.output.resolve()
    build(output)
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
