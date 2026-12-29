"""Run a pinned, read-only host on a simulated change. No account or model is used."""

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neuromast.fleet import Fleet
from neuromast.fleet.cli import initialize_demo


def main(root: Path) -> None:
    site = root / "site"
    plan = initialize_demo(site, run=False)
    python = sys.executable
    if any(c.isspace() for c in python):
        raise SystemExit("For the example shebang, use a virtual environment path without spaces.")
    runner = root / "read-turn"
    script = Path(__file__).with_name("read_turn.py").read_bytes()
    runner.write_bytes(f"#!{python} -I\n".encode() + script)
    runner.chmod(0o700)
    pin = hashlib.sha256(runner.read_bytes()).hexdigest()

    def agent(action: str, *args: str) -> dict[str, Any]:
        command = [
            python,
            "-I",
            "-m",
            "neuromast.cli",
            "agent",
            action,
            "--state",
            str(root / "inbox"),
            *args,
        ]
        result: dict[str, Any] = json.loads(subprocess.check_output(command, timeout=150))
        return result

    options = [
        "--home",
        str(site),
        "--once",
        "--interval",
        "1",
        "--cooldown",
        "1",
        "--runner",
        str(runner),
        pin,
    ]
    baseline = agent("run", *options)
    assert baseline["receipt"] is None
    print("Idle baseline. No turn.")
    time.sleep(baseline["next_poll_ms"] / 1000)
    with Fleet(site) as fleet:
        try:
            activated = fleet.deploy(plan["revision"])
            assert activated["outcome"] == "ok"
            reply = agent("run", *options)
            receipt = reply["receipt"]
            assert receipt["outcome"] == "completed"
            assert (root / receipt["id"]).read_text().strip() == "inspect"
            print("Read-only MCP turn. Fresh simulated advice to inspect the pot.")
            assert agent("receipt")["receipt"] == receipt
            print("Host record and completed receipt share the wake ID.")
            time.sleep(reply["next_poll_ms"] / 1000)
            unchanged = agent("run", *options)
            assert unchanged["receipt"] is None
            print("Unchanged site. No second turn.")
        finally:
            fleet.stop()


if __name__ == "__main__":
    with TemporaryDirectory() as location:
        main(Path(location))
