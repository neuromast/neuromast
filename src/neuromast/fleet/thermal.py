"""Locate CPU thermal counters without sampling them."""

from collections.abc import Iterator
from pathlib import Path


def cpu_temperature_files(root: Path) -> Iterator[Path]:
    """A thermal zone can belong to a battery or GPU. Require a CPU label."""
    try:
        zones = sorted(root.glob("thermal_zone*"))
    except OSError:
        return
    for zone in zones:
        try:
            name = (zone / "type").read_text(encoding="ascii").strip().lower().replace("_", "-")
        except (OSError, UnicodeError):
            continue
        if name in ("cpu-thermal", "cpu-therm"):
            yield zone / "temp"
