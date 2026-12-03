"""Check the environment, then print each simulated fact with its unit, age and origin.

Run it from a Neuromast checkout's `src/` with `uv run python`. It exits 0 when `neuromast
doctor` passes and at least one fresh fact was read, and 1 otherwise.
"""

import argparse
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import neuromast


def main() -> int:
    """Run doctor, then read every fact the read grant can see."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="the simulator's records; ~/.neuromast/sim")
    home: Path | None = parser.parse_args().home
    doctor = [sys.executable, "-m", "neuromast.cli", "doctor"]
    checked = subprocess.run(doctor, capture_output=True, text=True, check=False)
    print(checked.stdout, end="")
    if checked.returncode:
        print("doctor failed: fix the first FAIL line, then run this again", file=sys.stderr)
        return 1
    facts = neuromast.observe(neuromast.Options(home=home))
    now = datetime.now(UTC)
    for fact in facts:
        age_s = (now - datetime.fromisoformat(str(fact["observed"]))).total_seconds()
        origin = "simulated" if fact.get("simulated") else "real"
        unit = fact.get("unit", "(no unit)")
        print(f"FACT  {fact['fact']} {fact['value']} {unit}, {age_s:.1f} s old,", end=" ")
        print(f"{fact['kind']}, {fact['state']}, {origin}, from {fact['producer']}")
    if not any(fact["state"] == "fresh" for fact in facts):
        print("no fresh fact: read troubleshooting in the docs", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
