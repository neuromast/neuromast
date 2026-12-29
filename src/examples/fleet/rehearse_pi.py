"""Offline Pi and Jetson rehearsal. No hardware, SSH connection or model process."""

from pathlib import Path
from tempfile import TemporaryDirectory

from neuromast.fleet import Fleet, Program, Site, initialize
from neuromast.fleet.schema import Obj, Replay, decode

HERE = Path(__file__).resolve().parent


def load(profile: str, part: str) -> Obj:
    return decode((HERE / f"{profile}-{part}.json").read_bytes())


def rehearse(home: Path, profile: str, readings: Obj) -> Obj:
    initialize(home, Site.model_validate(load(profile, "site")))
    with Fleet(home) as fleet:
        plan = fleet.plan(Program.model_validate(load(profile, "program")))
        result = fleet.replay(Replay(revision=plan["revision"], readings=readings))
        assert not fleet.status()["running"]
        return dict(result["facts"])


def main(root: Path) -> None:
    station = rehearse(root / "pi", "pi-pico", load("pi-pico", "readings"))
    print(
        "Pi and Pico    Soil count",
        station["raw"]["value"],
        "  Dry index",
        station["dry_index"]["value"],
    )
    readings = load("pi-jetson", "readings")
    readings["dry_index"] = station["dry_index"]["value"]
    for name, label in [("linked", "Link up  "), ("lost", "Link lost")]:
        if name == "lost":
            readings["dry_index"] = None
        facts = rehearse(root / name, "pi-jetson", readings)
        assert all(fact["simulated"] for fact in facts.values())
        assert facts["summary"]["state"] == "unknown"
        advice = facts["advice"]["value"] or "unknown"
        print(label, "    ESP32", facts["temperature"]["value"], "C   Classifier", advice)
    print("Scripted inputs only. USB, SSH and the language model stayed offline.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        main(Path(directory))
