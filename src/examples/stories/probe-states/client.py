"""Tell an unplugged soil probe from a dry pot: one fresh count, one unknown with its reason."""

import json
import tempfile
from pathlib import Path
from typing import Any, Literal

import anyio

from neuromast import Client, Options

FIELDS = ("value", "state", "why", "last_valid", "kind", "simulated")


async def soil(home: Path, count: int | Literal["open"]) -> dict[str, Any]:
    """The soil_raw fact in one nm_observe snapshot, with the simulated probe at `count`."""
    async with Client(Options(home=home, soil=count)) as client:
        facts = await client.observe("basil")
    return next(fact for fact in facts if fact["fact"] == "soil_raw")


def shown(fact: dict[str, Any], name: str) -> str:
    """One field as JSON; `last_valid` by its value; `-` where the fact has no such field."""
    if name not in fact:
        return "-"
    return json.dumps(fact[name]["value"] if name == "last_valid" else fact[name])


async def main(home: Path) -> None:
    # Simulated: 28000 is a dry pot (a higher count is drier); open is an unplugged probe.
    dry = await soil(home, 28000)
    unplugged = await soil(home, "open")
    assert (dry["value"], dry["state"]) == (28000, "fresh") and "why" not in dry
    assert (unplugged["value"], unplugged["state"]) == (None, "unknown")
    assert unplugged["why"] == "open_circuit" and unplugged["last_valid"]["value"] == 28000
    print(f"{'soil_raw':<12}{'dry pot':<14}unplugged probe")
    for name in FIELDS:
        print(f"{name:<12}{shown(dry, name):<14}{shown(unplugged, name)}")
    print("unplugged last_valid:", json.dumps(unplugged["last_valid"]))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder) / "sim")
