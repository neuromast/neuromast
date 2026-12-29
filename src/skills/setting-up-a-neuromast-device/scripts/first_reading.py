"""Check the environment, then print each simulated fact with its unit, age and origin.

Run from a checkout's `src/` with `.venv/bin/python`. It exits 0 when `neuromast
doctor` passes and at least one fresh fact was read, and 1 otherwise.
"""

import argparse
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import neuromast


def main() -> int:
    """Run doctor, then read every fact the read grant can see."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="keep simulator records in this separate home")
    home: Path | None = parser.parse_args().home
    doctor = [sys.executable, "-m", "neuromast.cli", "doctor"]
    checked = subprocess.run(doctor, capture_output=True, text=True, check=False)
    print(checked.stdout, end="")
    if checked.returncode:
        print("doctor failed: fix the first FAIL line, then run this again", file=sys.stderr)
        return 1
    if home is None:
        with TemporaryDirectory(prefix="nm-reading-") as scratch:
            facts = neuromast.observe(neuromast.Options(home=Path(scratch) / "sim"))
    else:
        facts = neuromast.observe(neuromast.Options(home=home))
    if any(fact.get("simulated") is not True for fact in facts):
        print("unexpected origin. Check the simulator before reporting facts.", file=sys.stderr)
        return 1
    now = datetime.now(UTC)
    for fact in facts:
        age_s = (now - datetime.fromisoformat(str(fact["observed"]))).total_seconds()
        unit = fact.get("unit", "(no unit)")
        print(f"FACT  {fact['fact']} {fact['value']} {unit}, {age_s:.1f} s old,", end=" ")
        print(f"{fact['kind']}, {fact['state']}, simulated, from {fact['producer']}")
    if not any(fact["state"] == "fresh" for fact in facts):
        print("no fresh fact: read troubleshooting in the docs", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
