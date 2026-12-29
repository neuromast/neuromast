"""Render the read-only recipe catalogue from the example registry and wiring sheets.

The short descriptions below are deliberately declarative. The source pages also
contain shell commands, owner-only procedures and output transcripts. None belongs
in a tool result. A new rig or evidence grade needs a review of its conditions.
"""

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

Record = dict[str, Any]


@dataclass(frozen=True)
class Rig:
    sample: str
    parts: tuple[str, ...]
    calibration: str
    conditions: tuple[str, ...]


@dataclass(frozen=True)
class Exercise:
    rig: Rig
    words: str
    steps: tuple[str, ...]
    conditions: tuple[str, ...] = ()


SOIL = Rig(
    "pico/soil-watch",
    (
        "Raspberry Pi Pico or PicoBricks carrier",
        "Analogue soil probe and a pull-down on the board side of the disconnect",
        "Local pairing button, USB data cable and meter",
        "Dry and drained-moist references in the intended potting medium",
    ),
    "The measured open band must be stable and below every connected reading. "
    "Overlapping dry and moist references support raw readings only. "
    "A replacement probe needs a new calibration.",
    (
        "The soil signal did not reach GP28 on the tested PicoBricks carrier. "
        "A floating input can produce a plausible count.",
        "The exact connector, supply and ADC range need local checks. "
        "The Pico 2 W needs an external pull-down on GP10.",
        "The read-only profile has no output. Loads stay disconnected.",
    ),
)

ROOM = Rig(
    "pico/enviro-monitor",
    ("Pico with matching headers", "Pimoroni Pico Enviro+ Pack", "USB data cable"),
    "Shading the light sensor checks its response. This establishes neither absolute accuracy "
    "nor an air-quality interpretation of gas resistance.",
    (
        "The board revision, header orientation, firmware and sensor drivers need local checks.",
        "The silent light sensor is a simulated fault. The read-only profile has no output.",
    ),
)

LED = Rig(
    "pico/led-pulse-with-stop",
    (
        "Dedicated Pico, USB data cable and meter",
        "Low-current indicator LED, current-limit resistor and enclosure",
        "Latching stop with two separate normally closed contacts and a local button",
        "Independent optical witness on a separate board and power supply for pulse trials",
    ),
    "The owner would verify both stop contacts and current limits with power off, then "
    "establish witness timing and acceptance tolerances before any pulse trial.",
    (
        "The scripted pin table is for the original Pico. Pico 2 W stop wiring differs.",
        "The dry bench needs a physical series stop and a separate latch input. "
        "The LED lead stays detached and the stop open through the M0 and M1 checks.",
        "Live pulses and physical cutoff remain unverified. The later stages need separate "
        "owner approval, a reviewed signing route and an independent witness.",
    ),
)

LOOP = Rig(
    "pico/light-loop",
    (*LED.parts, "Light sensor facing the LED inside the enclosure"),
    "The target and timing in the example are scripted. A bench trial would need a "
    "characterized sensor and a separate witness with its own fixed scoring window.",
    (
        *LED.conditions,
        "Only a fixed controller runs in simulation. Agent tuning and the M5 hardware build "
        "are unavailable. The stop needs independent qualification on that build.",
    ),
)

EXERCISES = {
    "parts-to-paired-device": Exercise(
        SOIL,
        "A read-only device matches the reviewed firmware, manifest and sensor references.",
        (
            "A scripted bundle exposes readings and no actions.",
            "The simulator rehearses contract checks, pairing and an authenticated first read.",
            "Board preparation, installation and pairing belong to the owner.",
        ),
    ),
    "soil-unplug": Exercise(
        SOIL,
        "A disconnected probe has no current value until a fresh reading follows recovery.",
        (
            "The simulation compares a connected count with an unplugged probe.",
            "An open circuit yields unknown. The previous valid count is historical.",
            "A new observation after reconnection demonstrates simulated recovery.",
        ),
    ),
    "room-sensors": Exercise(
        ROOM,
        "Loss of one sensor leaves the independent room readings available.",
        (
            "The simulation reports temperature, humidity, pressure, gas resistance and light.",
            "A missing light reply makes illuminance unknown while the other four stay fresh.",
            "The owner's bench comparison would use shaded and unshaded readings.",
        ),
    ),
    "press-the-stop": Exercise(
        LED,
        "An open stop interrupts LED current and leaves the device latched.",
        (
            "The simulation separates the physical current path from the latch input.",
            "A stop prevents new starts even after the link returns.",
            "Only a person at the bench can clear the latch after the stop closes.",
        ),
        ("The M2 pulse and M3 stop trials are pending. A link-loss trial needs power retained.",),
    ),
    "lose-the-agent": Exercise(
        LED,
        "The device timer ends each pulse independently of the requester.",
        (
            "The simulation compares a lost link, a silent host and a host still making calls.",
            "Silence closes the simulated window after its idle limit.",
            "A calling host can outlive its provider until a window limit is reached.",
        ),
        (
            "Provider loss cannot be inferred from host activity. M4 and M5 depend on a "
            "witnessed physical stop and a data-only disconnect that retains power.",
        ),
    ),
    "lose-a-reply": Exercise(
        LED,
        "One command keeps its original identity when its outcome is uncertain.",
        (
            "The simulation loses the reply and its first read-back.",
            "The original command ID identifies the receipt. No request is resent.",
            "An outcome without decisive evidence stays unknown, including after eviction.",
        ),
        (
            "The M2b trial needs a recorded M2 pass. A reported receipt cannot prove a "
            "physical pulse count without uninterrupted independent observation.",
        ),
    ),
    "tune-pulses-to-a-target": Exercise(
        LOOP,
        "An independent witness scores a fixed controller against a scripted light target.",
        (
            "The simulated controller varies the length of self-ending LED pulses.",
            "The simulated owner window limits starts, total on-time, idle time and end time.",
            "The requester cannot read or write the separate witness.",
        ),
    ),
}


def _pins(path: Path, access: str) -> list[Record]:
    sheet: Record = json.loads(path.read_bytes())
    rows: list[Record] = sheet["pins"]
    if (
        sheet["label"] != "scripted"
        or sheet["verified"] is not False
        or not rows
        or any(row["verified"] is not False for row in rows)
        or any(row["direction"] == "output" for row in rows) != (access == "acting")
    ):
        raise ValueError(f"review the wiring evidence and exercise access for {path.name}")
    return [
        {
            "signal": row["connects_to"],
            "pin": row["pin"],
            "voltage": f"{row['voltage_v']:g} V",
            "note": f"Scripted {row['direction']} candidate. Unverified on hardware.",
        }
        for row in rows
    ]


def render(src: Path) -> bytes:
    """Generate the packaged list and detail views in manifest order."""
    examples = src / "examples"
    manifest = tomllib.loads((examples / "manifest.toml").read_text(encoding="utf-8"))
    recipes: list[Record] = []
    details: dict[str, Record] = {}
    for entry in cast(list[Record], manifest["recipe"]):
        if entry["status"] == "archived":
            continue
        slug: str = entry["slug"]
        key = "recipe:" + slug
        if slug not in EXERCISES or key in details:
            raise ValueError(f"expected one reviewed description for {key}")
        exercise = EXERCISES[slug]
        rig = exercise.rig
        page = f"docs/recipes/{slug}.md"
        card = (src / entry["bench_card"]).read_text(encoding="utf-8")
        wiring = f"examples/{rig.sample}/wiring.json"
        if rig.sample not in entry["samples"] and f"../{rig.sample}/wiring.json" not in card:
            raise ValueError(f"check the wiring source for {key}")
        if (
            entry["status"] != "current"
            or entry["evidence"] != "simulated"
            or entry["real_record"]
            or entry["access"] not in {"read-only", "acting"}
            or not (src / page).is_file()
        ):
            raise ValueError(f"review the recipe evidence and conditions for {key}")
        identity = {"id": key, "title": entry["title"]}
        recipes.append(
            {
                **identity,
                "summary": f"Simulated exercise. {entry['summary']} Bench verification pending.",
                "platforms": entry["platforms"],
            }
        )
        details[key] = {
            **identity,
            "parts": rig.parts,
            "pins": _pins(src / wiring, entry["access"]),
            "calibration": rig.calibration,
            "objective_template": {
                "words": exercise.words,
                "conditions": [
                    "This simulated exercise grants no permissions. Bench verification is pending.",
                    *rig.conditions,
                    *exercise.conditions,
                ],
                "access": entry["access"],
                "evidence": entry["evidence"],
                "wiring_evidence": "scripted",
                "hardware_verified": False,
                "executable": False,
                "page": page,
                "bench_card": entry["bench_card"],
                "wiring": wiring,
            },
            "permitted_effects": [],
            "steps": exercise.steps,
        }
    return (
        json.dumps({"recipes": recipes, "details": details}, indent=2, ensure_ascii=False) + "\n"
    ).encode()
