#!/usr/bin/env python3
"""Dedicated Linux DS18B20 adapter. The owner chooses one sensor before registration."""

import hashlib
import json
import re
import sys
from pathlib import Path

SENSOR = "28-REPLACE"
DEVICES = Path("/sys/bus/w1/devices")


def main() -> None:
    if not re.fullmatch(r"28-[0-9a-f]{12}", SENSOR):
        raise SystemExit("Set SENSOR to the installed DS18B20 directory name first.")
    if sys.argv[1:] == ["--registration"]:
        path = Path(__file__).resolve()
        registration = {
            "kind": "adapter",
            "executable": str(path),
            "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            "inputs": 0,
            "output": "number",
            "fact_kind": "measured",
            "unit": "Cel",
            "timeout_s": 5,
        }
        print(json.dumps({"version": 1, "devices": {"probe": registration}}, indent=2))
        return
    if sys.argv[1:] or json.load(sys.stdin) != {"version": 1, "inputs": {}}:
        raise SystemExit("Expected one version 1 request with no inputs.")
    raw = (DEVICES / SENSOR / "temperature").read_text().strip()
    if not re.fullmatch(r"-?[0-9]{1,6}", raw) or not -55000 <= int(raw) <= 125000:
        raise SystemExit("Missing or invalid DS18B20 conversion.")
    print(json.dumps({"value": int(raw) / 1000}))


if __name__ == "__main__":
    main()
