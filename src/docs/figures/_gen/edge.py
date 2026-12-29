"""Two-site fleet example, owner review and reading freshness in a running deployment."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kit import Fig

FLEET = Path(__file__).resolve().parents[3] / "examples" / "fleet"


def _example(name: str) -> dict[str, Any]:
    return json.loads((FLEET / f"{name}.json").read_text(encoding="utf-8"))


SYSTEM = "Two sensor boards feed one local model"
DEPLOY = "A revision goes live only after a fresh first cycle"
FRESH = "When the Pi link fails, room readings still update"


def _heading(f: Fig) -> None:
    f.heading(f.title, 30)
    f.text(696, 30, "Scripted example", "tr", "end")


# Small original line drawings. All fit a 40 px square, with the name always in text too.
_ICONS = {
    "pot": (
        "M20 22 V13 Q20 4 34 4 Q34 16 20 15 M20 19 Q18 9 6 9 Q6 19 20 19 "
        "M7 22 H33 V26 H7 Z M10 26 L13 36 H27 L30 26"
    ),
    "pi": (
        "M6 7 H34 Q38 7 38 11 V29 Q38 33 34 33 H6 Q2 33 2 29 V11 Q2 7 6 7 Z "
        "M7 12 H8 M12 12 H13 M17 12 H18 M22 12 H23 M27 12 H28 M32 12 H33 "
        "M14 17 H24 V27 H14 Z M29 22 H33 M29 26 H33 M6 18 H9 V25 H6"
    ),
    "air": (
        "M10 23 V8 A4 4 0 0 1 18 8 V23 A7 7 0 1 1 10 23 Z M14 16 V30 "
        "M24 10 H29 Q34 10 34 6 M24 17 H36 M24 24 H29 Q34 24 34 28"
    ),
    "chip": (
        "M7 7 H33 V33 H7 Z M14 14 H26 V26 H14 Z "
        "M13 3 V7 M20 3 V7 M27 3 V7 M13 33 V37 M20 33 V37 M27 33 V37 "
        "M3 13 H7 M3 20 H7 M3 27 H7 M33 13 H37 M33 20 H37 M33 27 H37"
    ),
}


def _icon(f: Fig, x: int, y: int, key: str, colour: str, bg: str) -> None:
    f.els.append(
        f'<path d="{_ICONS[key]}" transform="translate({x} {y})" aria-hidden="true" '
        f'fill="none" stroke="@{colour}@" stroke-width="2" '
        'stroke-linejoin="round" stroke-linecap="round"/>'
    )
    f.lines_used.add(f"{colour}|{bg}")


def system() -> Fig:
    station = _example("pi-pico-program")["steps"]
    site = _example("pi-jetson-site")["devices"]
    steps = _example("pi-jetson-program")["steps"]
    model = site["edge"]["models"][steps["summary"]["model"]]["tag"]
    labels = " or ".join(steps["summary"]["choices"])
    f = Fig(
        "edge-system",
        SYSTEM,
        "In this scripted example, the Pico reads a soil probe over its ADC. A Raspberry "
        "Pi Zero 2 W reads the Pico over USB and computes dry_index. The Jetson pulls that "
        "one value over SSH. Its ESP32 supplies temperature over a separate USB link. "
        f"The classifier combines {' and '.join(steps['advice']['inputs'])}. The local "
        f"{model} model uses {' and '.join(steps['summary']['inputs'])} to return {labels}. "
        "The owner approves each site's program locally. The agent reads the result over MCP.",
    )
    if station["dry_index"]["source"] != "raw" or site["satellite"]["channels"] != {
        "dry_index": "dry_index"
    }:
        f.faults.append("check the Pi station's soil calculation and exported channel")
    _heading(f)

    # Continue through the host boundary to each step that consumes a reading.
    for x, w, icon, name, detail in (
        (24, 156, "pot", "Pico", "Soil probe"),
        (248, 216, "pi", "Pi Zero 2 W", "Computes dry index"),
        (494, 202, "air", "ESP32", "Air temperature"),
    ):
        box = f.box(x, 64, w, 76, "sense", [], shape="clip")
        _icon(f, x + 12, 82, icon, "te-s", "te-f")
        f.text(x + 62, 91, name, "th", fg="te-t", bg="te-f", owner=box, cls="board")
        f.text(x + 62, 113, detail, "ts", fg="te-u", bg="te-f", owner=box)
    f.arrow([(181, 102), (245, 102)], "sense")
    f.text(214, 88, "USB", "tz", "middle")
    f.zone(24, 196, 672, 146)
    f.arrow([(286, 141), (286, 244)], "sense")
    f.text(297, 168, "Jetson pulls via SSH", "tz")
    f.arrow([(595, 141), (595, 238)], "sense")
    f.text(606, 168, "USB", "tz")
    f.arrow([(595, 216), (352, 216), (352, 244)], "sense")
    f.mark(595, 216, "dot", "te-l")
    _icon(f, 78, 246, "chip", "gr-t", "bg")
    f.text(98, 304, "Jetson", "th", "middle", cls="board")
    f.box(172, 246, 210, 74, "infra", [("th", "Classifier"), ("ts", "Dry index + temperature")])
    f.arrow([(383, 283), (460, 283)], "sense")
    f.text(422, 268, "advice", "tm", "middle")
    f.box(
        462,
        240,
        218,
        86,
        "out",
        [("th", "Local model"), ("tm", model), ("ts", "Advice + temperature")],
        pitch=22,
    )

    f.person(48, 389)
    f.text(82, 398, "Owner", "th")
    f.text(82, 420, "Approves each site's program locally", "ts")
    f.arrow([(571, 327), (571, 374)], "sense")
    f.text(582, 359, "MCP", "tz")
    f.box(
        426,
        376,
        270,
        66,
        "agent",
        [("th", "Agent reads the result"), ("tm", labels)],
        shape="capsule",
    )
    return f


def deployment() -> Fig:
    f = Fig(
        "edge-deployment",
        DEPLOY,
        "A scripted deployment on a site with registered hardware. The agent plans the "
        "program, checks dependencies and tries scripted inputs. The owner reviews the exact "
        "revision and approves it locally. Deployment checks the model and boards, then "
        "samples once. Only a successful first cycle with fresh results changes the active "
        "revision. The watcher can keep sampling. Rollback retests the previous revision. "
        "Stop disables future cycles and leaves the hardware powered.",
    )
    _heading(f)
    stages = (
        (24, "agent", "1   Agent", "Plan and preflight", "Replay offline", "round"),
        (257, "out", "2   Owner", "Review this revision", "Approve locally", "round"),
        (490, "infra", "3   Deployment", "Test model and boards", "Sample once", "clip"),
    )
    for x, tone, title, line, detail, shape in stages:
        f.box(
            x,
            67,
            206,
            94,
            tone,
            [("th", title), ("ts", line), ("ts", detail)],
            pitch=23,
            shape=shape,
        )
    for x in (230, 463):
        f.arrow([(x, 114), (x + 24, 114)], dash=True)
    # The two outcomes are mutually exclusive, even for a rollback.
    f.arrow([(593, 162), (593, 187), (188, 187), (188, 250)], "sense")
    f.arrow([(593, 187), (593, 250)], "act")
    f.text(200, 208, "All checks pass", "tc", fg="te-t")
    f.text(200, 229, "and results are fresh", "tc", fg="te-t")
    f.text(581, 208, "A check fails", "tc", "end", fg="co-t")
    f.text(581, 229, "or data is stale or missing", "tc", "end", fg="co-t")
    f.box(
        24,
        252,
        326,
        68,
        "sense",
        [("th", "Activate the revision"), ("ts", "A running watcher switches too")],
    )
    f.box(
        370,
        252,
        326,
        68,
        "act",
        [("th", "Keep the current revision"), ("ts", "Inspect the failure before retrying")],
        dash=True,
    )
    f.text(24, 361, "Operating the active revision", "th")
    f.line(24, 381, 696, 381)
    for x, y, command, detail in (
        (24, 407, "watch", "Keep sampling between calls"),
        (24, 438, "status", "Check freshness and issues"),
        (370, 407, "rollback", "Retest before switching back"),
        (370, 438, "stop", "Disable future cycles"),
    ):
        f.text(x, y, command, "tp", fg="pu-t", cls="command")
        f.text(x + 90, y, detail, "ts")
    f.text(24, 480, "For a physical stop, use the equipment's local control.", "tn")
    return f


def _affected(steps: dict[str, Any]) -> set[str]:
    """Find every step downstream of a missing reading, independent of JSON key order."""
    lost = {"dry_index"}
    while True:
        missing = {k for k, v in steps.items() if lost.intersection(v.get("inputs", []))}
        if missing <= lost:
            return lost
        lost |= missing


def freshness() -> Fig:
    steps = _example("pi-jetson-program")["steps"]
    lost = _affected(steps)
    names = sorted(steps, key=lambda k: k not in lost)
    f = Fig(
        "edge-freshness",
        FRESH,
        "Three scripted cycles on a deployed Jetson. Initially all readings are fresh. "
        f"With the Pi offline, {', '.join(k for k in names if k in lost)} become unknown. "
        f"The independent steps {', '.join(k for k in names if k not in lost)} stay fresh. "
        "All results are fresh again after the link returns and a new cycle succeeds. "
        "Previous valid values are historical and never fill in for a missing input.",
    )
    _heading(f)
    f.text(24, 60, "Three cycles on the Jetson with the local model enabled", "tn")
    f.text(24, 105, "Program step", "th")
    columns = ((274, "Link up"), (444, "Pi offline"), (614, "Link restored"))
    for cx, label in columns:
        f.text(cx, 105, label, "th", "middle")
    f.arrow([(327, 105), (379, 105)])
    f.arrow([(508, 105), (542, 105)])
    f.line(24, 127, 696, 127)
    for row, key in enumerate(names):
        y = 155 + 39 * row
        if row == len(lost):
            f.line(24, y - 20, 696, y - 20, "zone", dash=True)
        f.text(24, y, key, "tp", fg="ink", cls="step")
        for col, (cx, _) in enumerate(columns):
            missing = col == 1 and key in lost
            prefix, mark, state = ("co", "cross", "unknown") if missing else ("te", "dot", "fresh")
            f.rect(cx - 80, y - 17, 160, 34, f"{prefix}-f")
            f.mark(cx - 50, y, mark, f"{prefix}-s")
            f.text(cx - 30, y, state, "tz", fg=f"{prefix}-t", bg=f"{prefix}-f", cls="state")
    bottom = 155 + 39 * len(names)
    f.line(24, bottom - 10, 696, bottom - 10)
    f.text(24, bottom + 15, "Site health", "tz", fg="ink")
    for (cx, _), health in zip(columns, ("healthy", "degraded", "healthy"), strict=True):
        f.text(cx, bottom + 15, health, "tp", "middle", fg="ink", cls="health")
    f.text(24, bottom + 59, "A missing input blocks every step that needs it.", "th")
    f.text(
        24, bottom + 83, "last_valid shows the previous result. New advice requires fresh inputs."
    )
    return f
