"""Run the conformance CLI on one Pico profile over a temporary pseudo-terminal."""

import argparse
import json
import os
import pty
import select
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from typing import Any

from examples.pico.lab import Lab, open_lab


def relay(master: int, lab: Lab, stop: Event) -> None:
    """Connect the CLI's serial bytes to the scripted firmware loop."""
    while not stop.is_set():
        if select.select([master], [], [], 0.05)[0]:
            incoming = os.read(master, 4096)
            if not incoming:
                return
            lab.write(incoming)
            outgoing = lab.read()
            while outgoing:
                outgoing = outgoing[os.write(master, outgoing) :]


def check_route(profile: str, home: Path) -> dict[str, Any]:
    with open_lab(profile, home) as (lab, _), ExitStack() as descriptors:
        key_in, key_out = os.pipe()
        descriptors.callback(os.close, key_in)
        with os.fdopen(key_out, "w") as key:
            key.write(lab.link.hex() + "\n")
        master, slave = pty.openpty()
        descriptors.callback(os.close, master)
        descriptors.callback(os.close, slave)
        command = [
            sys.executable,
            "-m",
            "neuromast.cli",
            "conformance",
            "run",
            "--target",
            f"serial:{os.ttyname(slave)}",
            "--link-key-file",
            f"/dev/fd/{key_in}",
            "--thing",
            lab.thing,
            "--json",
            "-",
        ]
        for ref in lab.maker["properties"]:
            command += ["--read-ref", ref]
        stop = Event()
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(relay, master, lab, stop)
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=25,
                    check=False,
                    pass_fds=(key_in,),
                )
            finally:
                stop.set()
            future.result()
    assert completed.returncode == 0, completed.stdout + completed.stderr
    report: dict[str, Any] = json.loads(completed.stdout)
    assert report["evidence_grade"] == "simulated"
    return {
        "label": report["evidence_grade"],
        "profile": profile,
        "target": report["target"],
        "checks": {entry["id"]: entry["verdict"] for entry in report["checks"]},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(check_route(args.profile, Path(folder)), indent=2))
