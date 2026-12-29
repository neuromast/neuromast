"""Wiring schematics for the board samples, drawn from each sample's wiring.json.

Each figure is a small schematic: the board as a block on the left with only the pins used, and
one net per pin running right through conventional symbols (resistor, LED, contacts, ground,
net labels and part boxes). A load-current path is a heavy coral conductor; sense and signal
nets are thin teal; supply and return nets are thin neutral. Two poles of one stop are joined by
a dashed mechanical link.

The pin names, their order, the direction words and the voltages come from wiring.json, so a
figure cannot drift from it: when the file changes, `build.py --check` reports the figure out of
date. Every part names words that must appear in its pin's `connects_to`, or the build fails.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from kit import Fig, text_width

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
BANNER = "Candidate wiring, unverified: check against a photograph of your board"
FIRMWARE_FREE = ("the only part that", "does not depend", "on firmware")
FIRMWARE_FREE_PHRASE = "the only part that does not depend on firmware"

PICO = "Raspberry Pi Pico"
C3 = "ESP32-C3 development board"
CYBERBRICK = "CyberBrick core (ESP32-C3)"
FIRST_PICO = "tutorials/first-pico.md"
FIRST_ESP32 = "tutorials/first-esp32.md"

W = 720
BOARD_X0, BOARD_X1 = 24, 168

WIRE_WORDS = {
    "input": "input",
    "output": "output",
    "bidirectional": "both ways",
    "power": "power out",
    "ground": "ground",
    "return": "return",
    "supply": "supply in",
}
NET_STYLE = {  # net kind -> (colour token, heavy)
    "load": ("co-l", True),
    "sense": ("te-l", False),
    "supply": ("line", False),
}


@dataclass(frozen=True)
class El:
    """One element on a pin's net, at centre x (a box's left edge)."""

    kind: str  # R, LED, NC, NO, BTN, GND, NET, BOX, THRU (through a box above), PD, J, NOCONN, MOD
    x: float
    above: tuple[str, ...] = ()
    below: tuple[str, ...] = ()
    match: tuple[str, ...] = ()  # words that must appear in the pin's connects_to
    tag: str = ""  # a name for a mechanical link
    w: float = 0  # a box's width
    lines: tuple[tuple[str, str], ...] = ()  # a box's text
    dash: bool = False  # a box drawn dashed: on the board, stock wiring
    h: float = 0  # a box's height, to span the next net too; its top is 22 px above this net
    label_dx: float = 0  # leave room for the dashed link between stop contacts


@dataclass(frozen=True)
class Row:
    pin: str
    net: str  # load, sense or supply
    els: tuple[El, ...]
    gap: float = 72  # from this net to the next
    note: str = ""  # reference text under the net, beside the board


@dataclass(frozen=True)
class Module:
    """A part that several nets end on, drawn as one block on the right."""

    title: tuple[str, ...]
    x: float


@dataclass(frozen=True)
class Sample:
    path: str  # under src/examples/
    board: str
    title: str  # the message: what the circuit does
    tutorial: str  # the tutorial page that embeds it, relative to docs/, or "" for none
    rows: tuple[Row, ...]
    links: tuple[tuple[str, str, str], ...] = ()  # (tag, tag, label): poles of one stop
    callout: tuple[str, float, float, tuple[str, ...]] = ("", 0, 0, ())  # pin, x, dy, lines
    module: Module | None = None
    connector: tuple[float, str] = (0, "")  # x, label: a plug-in boundary
    onboard: tuple[str, ...] = ()  # lines inside the board block, below the pins
    witness: tuple[str, ...] = ()  # a second board with no wired connection
    notes: tuple[str, ...] = ()
    stop: str = ""  # for acting samples: how the stop is wired, for the alt text
    first_y: float = 0  # extra space above the first net, for a module title
    enable: tuple[str, float, str, str] = ("", 0, "", "")  # pin, x, box above, box below
    link_left: bool = False  # put the mechanical link's label on its left
    link_dy: float = 0
    board_x1: float = BOARD_X1  # the board block's right edge, wider for long pin names

    @property
    def name(self) -> str:
        return "wiring-" + self.path.replace("/", "-")

    @property
    def message(self) -> str:
        return self.title + "."

    def pins(self) -> list[dict[str, object]]:
        doc = json.loads((EXAMPLES / self.path / "wiring.json").read_text(encoding="utf-8"))
        return list(doc["pins"])


def voltage(pin: dict[str, object]) -> str:
    """The voltage as wiring.json states it: a number of volts or a phrase."""
    if "voltage_v" in pin:
        return f"{float(str(pin['voltage_v'])):g} V"
    return str(pin.get("voltage", "not stated"))


def pin_detail(pin: dict[str, object]) -> str:
    role = f"{pin['direction']}, {voltage(pin)}"
    if pin["pin"] == "USB" and pin["direction"] == "bidirectional":
        role = f"two-way data, {voltage(pin)} from host"
    if pin["pin"] == "3V3 / GND":
        role = f"separate supply and return, {voltage(pin)}"
    return f"{pin['pin']}, {role}. {pin['connects_to']}"


def wrap(s: str, style: str, width: float) -> list[str]:
    lines: list[str] = []
    for word in s.split():
        if lines and text_width(f"{lines[-1]} {word}", style) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def conductors(pin: str, y: float) -> list[float]:
    """Each pin in a grouped label gets its own conductor, including supply and return."""
    n = len(pin.split(" / "))
    return [y + (i - (n - 1) / 2) * 10 for i in range(n)]


def controls(
    f: Fig,
    sample: Sample,
    ys: dict[str, float],
    rects: dict[str, tuple[float, float, float, float]],
) -> None:
    pin, ex, first, second = sample.enable
    if not pin:
        return
    start, end = ys[pin], rects[second][1]
    if start < rects[first][1]:
        # The keypad has two parallel enables. The second passes the SPI outputs
        # and supply without joining them. Clear each crossing before drawing it.
        for name, y in ys.items():
            if rects[first][1] < y < end:
                for cy in conductors(name, y):
                    f.rect(ex - 4, cy - 2, 8, 4, "bg")
        x = (rects[first][0] + rects[first][2]) / 2
        fork = rects[first][1] - 38
        f.wire([(ex, fork), (x, fork), (x, rects[first][1])], "te-l")
        f.mark(ex, fork, "dot", "te-l")
        f.text(x - 8, rects[first][1] - 15, "enable", "tr", "end")
        f.wire([(ex, start), (ex, end)], "te-l")
    else:
        # On the OLED board contact A feeds the junction between the two switches.
        f.wire([(ex, rects[first][3]), (ex, end)], "co-l")
        f.text(ex - 8, rects[first][3] + 14, "enable", "tr", "end")
    f.text(ex - 8, end - 14, "enable", "tr", "end")


def draw(s: Sample) -> Fig:
    pins = s.pins()
    by_name = {str(p["pin"]): p for p in pins}
    rows = ". ".join(map(pin_detail, pins))
    detail = " ".join(line for line in (s.stop, *s.witness, *s.notes) if line)
    f = Fig(
        s.name,
        s.title,
        f"{s.title}. {BANNER}. A schematic for the {s.path} sample: the {s.board} on the left "
        "shows only the pins used, and each pin's net runs right through its parts. A heavy "
        "line marks the load or cutoff path. Thin lines carry signals, supply or return. "
        f"{rows}. {detail} Pins and voltages are scripted, from "
        f"examples/{s.path}/wiring.json. None has been checked on "
        "a board.",
    )
    drawn = [r.pin for r in s.rows]
    if drawn != [str(p["pin"]) for p in pins]:
        f.faults.append(f"rows {drawn} are not the pins of wiring.json in order")
    for r in s.rows:
        if r.pin not in by_name:
            f.faults.append(f"row for a pin not in wiring.json: {r.pin}")
            continue
        text = str(by_name[r.pin]["connects_to"]).casefold()
        for left, right in pairwise(r.els):
            end = s.module.x if right.kind == "MOD" and s.module else right.x
            if left.kind in {"NC", "NO", "BTN", "LED", "R"} and end - left.x < 24:
                f.faults.append(f"{r.pin}: {left.kind} too close to {right.kind}")
        for el in r.els:
            for word in el.match:
                if word.casefold() not in text:
                    f.faults.append(f'{r.pin}: "{word}" is not in its connects_to')

    y = f.headline(s.title)
    f.box(24, y + 2, W - 48, 34, "out", [("th", BANNER)], pitch=18)
    top = y + 54
    name_lines = wrap(s.board, "th", s.board_x1 - BOARD_X0 - 16)
    head = 20 + 20 * len(name_lines) + 12
    ny = top + head + 30 + s.first_y
    ys: dict[str, float] = {}
    for r in s.rows:
        ys[r.pin] = ny
        ny += r.gap
    last = ny - s.rows[-1].gap
    bottom = last + 34 + 18 * len(s.onboard)
    f.rect(BOARD_X0, top, s.board_x1 - BOARD_X0, bottom - top, "gr-f", "gr-s")
    for i, ln in enumerate(name_lines):
        f.text((BOARD_X0 + s.board_x1) / 2, top + 20 + 20 * i, ln, "th", "middle", "gr-t", "gr-f")
    f.text(
        (BOARD_X0 + s.board_x1) / 2,
        top + 20 + 20 * len(name_lines),
        "pins used",
        "tr",
        "middle",
        "gr-u",
        "gr-f",
    )
    for i, ln in enumerate(s.onboard):
        f.text(BOARD_X0 + 10, last + 34 + 18 * i, ln, "tr", fg="gr-u", bg="gr-f")

    mod_id = None
    if s.module is not None:
        ends = [ys[r.pin] for r in s.rows if any(e.kind == "MOD" for e in r.els)]
        m0, m1 = min(ends) - 26 - 20 * len(s.module.title), max(ends) + 26
        mod_id = f.box(s.module.x, m0, W - 24 - s.module.x, m1 - m0, "infra", [], shape="square")
        for i, ln in enumerate(s.module.title):
            f.text(
                (s.module.x + W - 24) / 2,
                m0 + 22 + 20 * i,
                ln,
                "th" if i == 0 else "ts",
                "middle",
                fg="gr-t" if i == 0 else "gr-u",
                bg="gr-f",
                owner=mod_id,
            )
    if s.connector[1]:
        cx, label = s.connector
        f.line(cx, top + 14, cx, last + 30, "zone", dash=True)
        f.text(cx, top + 2, label, "tz", "middle")

    tags: dict[str, tuple[float, float]] = {}
    rects: dict[str, tuple[float, float, float, float]] = {}
    for r in s.rows:
        p = by_name.get(r.pin, {})
        yy = ys[r.pin]
        colour, heavy = NET_STYLE[r.net]
        f.text(s.board_x1 - 8, yy, r.pin, "tp", "end", "gr-t", "gr-f", cls="pin")
        word = WIRE_WORDS.get(str(p.get("direction", "")), str(p.get("direction", "")))
        strands = conductors(r.pin, yy)
        usb = r.pin == "USB" and word == "both ways"
        if usb:
            end = r.els[0].x
            f.arrow([(s.board_x1 + 2, yy - 8), (end - 2, yy - 8)], "sense", tail=True)
            f.arrow([(end, yy + 8), (s.board_x1 + 2, yy + 8)])
            f.text(s.board_x1 + 8, yy - 21, "USB data both ways", "tr")
            f.text(s.board_x1 + 8, yy + 21, f"{voltage(p)} from host", "tr")
        elif any(e.kind == "NOCONN" for e in r.els):
            f.text(s.board_x1 + 46, yy, f"Disconnected · {voltage(p)}", "ts")
        else:
            if r.pin.endswith(" / GND"):
                word = "supply / return"
            f.text(s.board_x1 + 8, strands[0] - 12, f"{word} · {voltage(p)}", "tr")
        if r.note:
            f.text(s.board_x1 + 8, yy + 14, r.note, "tr")
        ends = [
            (s.module.x if e.kind == "MOD" and s.module else e.x)
            for e in r.els
            if e.kind not in ("PD", "NOCONN", "THRU")
        ]
        if ends and not usb:
            gaps = sorted((e.x, e.x + e.w) for e in r.els if e.kind in ("BOX", "THRU"))
            for cy in strands:
                x = float(s.board_x1)
                for g0, g1 in gaps:
                    f.wire([(x, cy), (g0, cy)], colour, heavy=heavy)
                    x = g1
                if max(ends) > x:
                    f.wire([(x, cy), (max(ends), cy)], colour, heavy=heavy)
                f.mark(s.board_x1, cy, "dot", colour)
        for e in r.els:
            sc = colour if heavy else "line"
            if e.kind in ("R", "LED"):
                f.symbol("resistor" if e.kind == "R" else "led", e.x, yy, sc)
            elif e.kind in ("NC", "NO", "BTN"):
                f.symbol({"NC": "nc", "NO": "no", "BTN": "button"}[e.kind], e.x, yy, sc)
            elif e.kind == "GND":
                f.symbol("gnd", e.x, yy, sc)
            elif e.kind == "NOCONN":
                f.symbol("noconn", e.x, yy, "co-l")
            elif e.kind == "NET":
                f.text(e.x + 6, yy, e.above[0], "tp", fg="ink")
            elif e.kind == "PD":
                f.mark(e.x, yy, "dot", colour)
                f.wire([(e.x, yy), (e.x, yy + 62)], "line", checked=False)
                f.symbol("gnd", e.x, yy + 62, "line")
                f.els.append(
                    f'<rect x="{e.x - 6:g}" y="{yy + 18:g}" width="12" height="30" '
                    'fill="@bg@" stroke="@line@" stroke-width="2"/>'
                )
                for i, ln in enumerate(e.below):
                    if e.above == ("left",):
                        f.text(e.x - 14, yy + 26 + 18 * i, ln, "tn", "end")
                    else:
                        f.text(e.x + 14, yy + 26 + 18 * i, ln, "tn")
            elif e.kind == "BOX":
                h = e.h or 20 * len(e.lines) + 18
                y0 = yy - 22 if e.h else yy - h / 2
                f.box(e.x, y0, e.w, h, "infra", list(e.lines), shape="square", dash=e.dash)
                rects[r.pin] = (e.x, y0, e.x + e.w, y0 + h)
            elif e.kind == "J":
                f.mark(e.x, yy, "dot", colour)
            elif e.kind == "MOD":
                f.text(
                    (s.module.x if s.module else 0) + 10,
                    yy,
                    e.above[0],
                    "tm",
                    fg="gr-u",
                    bg="gr-f",
                    owner=mod_id,
                )
            if e.tag:
                tags[e.tag] = (e.x, yy)
            if e.kind in ("NET", "MOD", "PD", "J", "THRU"):
                continue
            for i, ln in enumerate(reversed(e.above)):
                f.text(e.x + e.label_dx, yy - 28 - 18 * i, ln, "tn", "middle")
            dy = 36 if e.kind == "GND" else 22
            for i, ln in enumerate(e.below):
                f.text(e.x + e.label_dx, yy + dy + 18 * i, ln, "tn", "middle")
    for a, b, label in s.links:
        (xa, ya), (xb, yb) = tags[a], tags[b]
        f.line(xa, ya + 8, xb, yb - 8, "co-l", dash=True)
        label_y = (ya + yb) / 2 + s.link_dy
        if s.link_left:
            f.text(xa - 10, label_y, label, "tc", "end", fg="co-t")
        else:
            f.text(xa + 10, label_y, label, "tc", fg="co-t")
    controls(f, s, ys, rects)
    pin, cx, dy, lines = s.callout
    if pin:
        for i, ln in enumerate(lines):
            f.text(cx, ys[pin] + dy + 18 * i, ln, "tn", fg="co-t")

    yb = bottom + 30
    if s.witness:
        f.box(
            24,
            yb,
            W - 48,
            84,
            "infra",
            [("th", "Independent optical witness"), *(("ts", ln) for ln in s.witness)],
            dash=True,
        )
        yb += 110
    if s.links:
        f.text(24, yb, "NC contacts are closed at rest. Operating the stop opens both.", "tc")
        yb += 24
    for note in (
        *s.notes,
        f"Pins and voltages are scripted in examples/{s.path}/wiring.json. "
        "This circuit awaits bench verification.",
    ):
        for ln in wrap(note, "tn", W - 96):
            f.text(24, yb, ln, "tn")
            yb += 20
        yb += 4
    if any(r.net == "load" for r in s.rows):
        words = " ".join(" ".join(s.callout[3]).split())
        if FIRMWARE_FREE_PHRASE not in words:
            f.faults.append("the series contact lacks the firmware-free words")
    return f


# -- the samples ----------------------------------------------------------------------------

PULL_DOWN = "internal pull-down"
PULL_UP = "internal pull-up"
SAFETY_NOTE = "Safe state, device limits and local approval: see the four safety items."


def _led_sample(*, loop: bool) -> Sample:
    """The light loop adds one analogue input and changes the button's job."""
    rows = (
        Row(
            "GP15",
            "load",
            (
                El("R", 300, ("resistor",), match=("resistor",)),
                El("LED", 380, ("LED",), match=("LED",)),
                El("NC", 460, ("contact A, NC",), match=("NC stop contact A",), tag="A"),
                El("GND", 530, match=("GND",)),
            ),
            gap=96,
        ),
        Row(
            "GP16",
            "sense",
            (
                El(
                    "NC",
                    460,
                    below=("contact B, NC:", "sense only"),
                    match=("contact B",),
                    tag="B",
                ),
                El("NET", 500, ("3V3",)),
            ),
            gap=88,
            note=PULL_DOWN,
        ),
        Row(
            "GP10",
            "sense",
            (
                El(
                    "BTN",
                    460,
                    below=(
                        "local button, NO" if loop else "local button, NO:",
                        "clear the boot latch" if loop else "reset; press for a pulse",
                    ),
                    match=("normally open",),
                ),
                El("NET", 500, ("3V3",)),
            ),
            gap=92 if loop else 78,
            note=PULL_DOWN,
        ),
    )
    if loop:
        rows += (
            Row(
                "GP26",
                "sense",
                (
                    El(
                        "BOX",
                        350,
                        match=("light sensor output", "facing the LED"),
                        w=220,
                        lines=(("th", "Local feedback"), ("ts", "Light sensor on this Pico")),
                    ),
                ),
                gap=64,
            ),
        )
    rows += (
        Row("3V3 OUT", "supply", (El("NET", 500, ("3V3",)),), gap=56),
        Row(
            "GND",
            "supply",
            (El("GND", 530, below=("common return",), match=("return",)),),
        ),
    )
    return Sample(
        "pico/light-loop" if loop else "pico/led-pulse-with-stop",
        PICO,
        "GP26 measures the light while contact A can cut LED current"
        if loop
        else "Opening stop contact A breaks the LED current without firmware",
        "" if loop else FIRST_PICO,
        rows=rows,
        links=(("A", "B", "one latching stop"),),
        callout=("GP15", 560, -36, ("Contact A is", *FIRMWARE_FREE)),
        witness=(
            "The witness uses its own powered board. A second sensor faces the same LED.",
            "It has no wire to this Pico and no data route to the agent.",
        )
        if loop
        else (),
        notes=(
            "Contact A carries the LED current. Contact B tells the firmware to latch until "
            "the owner resets it by hand.",
            SAFETY_NOTE,
        ),
        stop="Stop contact A is in series with the LED current, the only part that does not "
        "depend on firmware; stop contact B, a separate pole of the same latching stop, only "
        "tells the firmware to latch.",
    )


BOARDS: tuple[Sample, ...] = (
    Sample(
        "pico/enviro-monitor",
        PICO,
        "The Enviro+ uses five Pico pins with no actuator commands",
        FIRST_PICO,
        rows=(
            Row("GP4", "sense", (El("MOD", 0, ("SDA",), match=("SDA",)),), gap=48),
            Row("GP5", "sense", (El("MOD", 0, ("SCL",), match=("SCL",)),), gap=48),
            Row("GP12", "sense", (El("MOD", 0, ("button A",), match=("button A",)),), gap=48),
            Row("3V3 OUT", "supply", (El("MOD", 0, ("supply",), match=("supply",)),), gap=48),
            Row("GND", "supply", (El("MOD", 0, ("common return",), match=("return",)),)),
        ),
        module=Module(("Pico Enviro+", "BME688 · LTR-559"), 470),
        connector=(410, "direct header"),
        first_y=10,
        notes=(
            "Read-only: the profile exports no action, so there is nothing to stop. Seat the "
            "Enviro+ the right way round on the header: check its orientation mark.",
        ),
    ),
    Sample(
        "pico/soil-watch",
        PICO,
        "The soil signal's pull-down stays on the Pico side of the probe connector",
        FIRST_PICO,
        rows=(
            Row(
                "GP28",
                "sense",
                (
                    El("PD", 330, below=("pull-down,", "board side"), match=("pull-down",)),
                    El("MOD", 0, ("signal",), match=("soil signal",)),
                ),
                gap=120,
            ),
            Row(
                "GP10",
                "sense",
                (
                    El("BTN", 340, below=("active-high button",), match=("active-high button",)),
                    El("NET", 380, ("3V3",)),
                ),
                gap=80,
                note="low at rest",
            ),
            Row(
                "3V3 OUT",
                "supply",
                (El("MOD", 0, ("supply",), match=("probe supply",)),),
                gap=56,
            ),
            Row("GND", "supply", (El("MOD", 0, ("return",), match=("probe return",)),)),
        ),
        module=Module(("Soil probe",), 530),
        connector=(470, "probe connector"),
        notes=(
            "The RP2040 profile uses a pull-down on GP10. Check the external pull-down "
            "requirements separately for Pico 2 W.",
            "Power the probe from 3V3 only if it is rated for the Pico rail. Carrier revisions "
            "wire the ADC differently. Find your actual connector before wiring.",
        ),
    ),
    _led_sample(loop=False),
    _led_sample(loop=True),
    Sample(
        "pico/oled-notice",
        PICO,
        "One stop contact switches off the OLED's power and isolates its bus",
        FIRST_PICO,
        rows=(
            Row(
                "GP4",
                "sense",
                (
                    El(
                        "BOX",
                        445,
                        w=110,
                        h=84,
                        lines=(("th", "bus switch"), ("ts", "2 channels")),
                        match=("bus switch",),
                    ),
                    El("MOD", 0, ("SDA",), match=("SDA",)),
                ),
                gap=40,
            ),
            Row(
                "GP5",
                "sense",
                (El("THRU", 445, w=110, match=("same bus switch",)), El("MOD", 0, ("SCL",))),
                gap=84,
            ),
            Row(
                "GP10",
                "sense",
                (
                    El("BTN", 340, below=("local button, NO",), match=("normally open",)),
                    El("NET", 380, ("3V3",)),
                ),
                gap=84,
                note=PULL_DOWN,
            ),
            Row(
                "GP15",
                "load",
                (
                    El("NC", 340, ("contact A, NC",), match=("NC contact A",), tag="A"),
                    El("PD", 430, ("left",), below=("pull-down",), match=("pull-down",)),
                    El("J", 500, match=("gate enables",)),
                ),
                gap=96,
            ),
            Row(
                "GP16",
                "sense",
                (
                    El(
                        "NC",
                        340,
                        below=("contact B, NC:", "sense only"),
                        match=("contact B",),
                        tag="B",
                    ),
                    El("NET", 380, ("3V3",)),
                ),
                gap=88,
                note=PULL_DOWN,
            ),
            Row(
                "3V3 OUT",
                "supply",
                (
                    El(
                        "BOX",
                        445,
                        w=110,
                        lines=(("th", "load switch"), ("ts", "discharges")),
                        match=("load switch", "discharge"),
                    ),
                    El("MOD", 0, ("VCC",), match=("OLED VCC",)),
                ),
                gap=56,
            ),
            Row("GND", "supply", (El("MOD", 0, ("GND",), match=("common return",)),)),
        ),
        module=Module(("OLED",), 636),
        links=(("A", "B", "one latching stop"),),
        enable=("GP15", 500, "GP4", "3V3 OUT"),
        link_left=True,
        callout=(
            "GP10",
            512,
            -30,
            ("A open: both", "enables go low.", "Contact A is", *FIRMWARE_FREE),
        ),
        notes=(
            "Contact A feeds the enable inputs of both switches, held low by the pull-down when "
            "A opens: the load switch cuts and discharges the OLED's supply, and the bus switch "
            "isolates SDA and SCL so the display cannot be back-fed. B only tells the firmware, "
            "which latches.",
            SAFETY_NOTE,
        ),
        stop="Stop contact A is in the enable path of the OLED's load switch and bus switch, "
        "the only part that does not depend on firmware; stop contact B, a separate pole of "
        "the same latching stop, only tells the firmware to latch.",
    ),
    Sample(
        "pico/keypad-status-board",
        PICO,
        "Series contact A cuts the keypad's light rail without firmware",
        "",
        rows=(
            Row(
                "GP4 / GP5",
                "sense",
                (El("MOD", 0, ("TCA9555 SDA / SCL",), match=("TCA9555",)),),
                gap=64,
            ),
            Row(
                "GP10",
                "sense",
                (
                    El("BTN", 416, below=("owner button, NO",), match=("momentary owner control",)),
                    El("NET", 456, ("3V3",)),
                ),
                gap=84,
                note=PULL_DOWN,
            ),
            Row(
                "GP15",
                "sense",
                (
                    El("PD", 380, ("left",), below=("pull-down",), match=("external pull-down",)),
                    El("J", 514, match=("normally-off", "bus gate")),
                ),
                gap=96,
            ),
            Row(
                "GP16",
                "sense",
                (
                    El(
                        "NC",
                        416,
                        below=("B, NC", "sense only"),
                        match=("normally closed stop-sense pole",),
                        tag="B",
                        label_dx=-57,
                    ),
                    El("NET", 456, ("3V3",)),
                ),
                gap=96,
                note=PULL_DOWN,
            ),
            Row(
                "GP17 / GP18 / GP19",
                "sense",
                (
                    El(
                        "BOX",
                        430,
                        w=70,
                        lines=(("ts", "SPI"), ("ts", "isolator")),
                        match=("isolated",),
                    ),
                    El("MOD", 0, ("APA102 bus",), match=("APA102",)),
                ),
                gap=88,
            ),
            Row(
                "3V3 / GND",
                "supply",
                (El("MOD", 0, ("expander 3V3 / GND",), match=("expander power", "return")),),
                gap=124,
            ),
            Row(
                "VBUS",
                "load",
                (
                    El(
                        "NC",
                        416,
                        ("contact A, NC",),
                        match=("normally closed series stop",),
                        tag="A",
                        label_dx=-58,
                    ),
                    El(
                        "BOX",
                        442,
                        w=82,
                        lines=(("ts", "load"), ("ts", "switch")),
                        match=("normally-off load switch",),
                    ),
                    El("MOD", 0, ("light rail",), match=("base VBUS",)),
                ),
            ),
        ),
        module=Module(("RGB Keypad Base", "TCA9555 · APA102"), 530),
        links=(("B", "A", "shared stop"),),
        link_left=True,
        link_dy=-19,
        enable=("GP15", 514, "GP17 / GP18 / GP19", "VBUS"),
        board_x1=208,
        callout=("VBUS", 226, -102, ("Contact A is", *FIRMWARE_FREE)),
        notes=(
            "Contact A carries the light rail's current from the sole USB supply. Contact B "
            "tells the firmware to latch. GP15 enables the load switch and the SPI isolator. "
            "The pull-down holds both off by default.",
            SAFETY_NOTE,
        ),
        stop="Stop contact A is in series with the keypad base's light-rail supply, the only "
        "part that does not depend on firmware; stop contact B, a separate pole of the same "
        "latching stop, only tells the firmware to latch.",
    ),
    Sample(
        "esp32/c3-button-led",
        C3,
        "Pole A cuts the LED current without firmware; pole B tells the firmware to latch",
        FIRST_ESP32,
        rows=(
            Row(
                "GPIO3",
                "sense",
                (
                    El("BTN", 460, below=("local button, NO",), match=("momentary button",)),
                    El("GND", 530, match=("GND",)),
                ),
                gap=84,
                note=PULL_UP,
            ),
            Row(
                "GPIO10",
                "load",
                (
                    El("PD", 260, below=("10 kΩ", "pull-down"), match=("pulldown",)),
                    El("R", 330, ("1 kΩ",), match=("1 kΩ resistor",)),
                    El("NC", 400, ("pole A, NC",), match=("stop pole A",), tag="A"),
                    El("LED", 470, ("LED",), match=("LED anode",)),
                    El("GND", 530),
                ),
                gap=110,
            ),
            Row(
                "GPIO1",
                "sense",
                (
                    El(
                        "NC",
                        400,
                        below=("pole B, NC:", "sense only"),
                        match=("stop pole B",),
                        tag="B",
                    ),
                    El("GND", 530, match=("GND",)),
                ),
                gap=88,
                note=PULL_UP,
            ),
            Row(
                "GND",
                "supply",
                (El("GND", 530, below=("common return",), match=("cathode",)),),
                gap=74,
            ),
            Row(
                "USB",
                "supply",
                (
                    El(
                        "BOX",
                        364,
                        w=260,
                        lines=(("th", "Host USB cable"), ("ts", "data and supply")),
                        match=("host data cable",),
                    ),
                ),
            ),
        ),
        links=(("A", "B", "one latching stop"),),
        callout=("GPIO10", 560, -36, ("Pole A is", *FIRMWARE_FREE)),
        notes=(
            "Poles A and B belong to one latching stop: A carries the LED current; B only "
            "tells the firmware, which latches until a local reset.",
            SAFETY_NOTE,
        ),
        stop="Stop pole A is in series with the LED current, the only part that does not "
        "depend on firmware; stop pole B, on the same latching stop, only tells the firmware "
        "to latch.",
    ),
    Sample(
        "esp32/room-sensor",
        C3,
        "The external reed contact is the only part you wire to the room sensor",
        FIRST_ESP32,
        rows=(
            Row(
                "GPIO4",
                "sense",
                (
                    El("NO", 470, ("dry reed contact, NO",), match=("reed contact",)),
                    El("GND", 540, below=("board GND",), match=("GND",)),
                ),
                gap=88,
                note=PULL_UP,
            ),
            Row(
                "GPIO9",
                "sense",
                (
                    El(
                        "BOX",
                        300,
                        w=290,
                        lines=(("th", "BOOT button, on the board"), ("ts", "pairing, after boot")),
                        dash=True,
                        match=("BOOT button",),
                    ),
                ),
                gap=80,
            ),
            Row(
                "USB",
                "supply",
                (
                    El(
                        "BOX",
                        364,
                        w=290,
                        lines=(("th", "Host USB cable"), ("ts", "data and supply")),
                        match=("host data cable",),
                    ),
                ),
            ),
        ),
        onboard=("die temperature", "sensor: inside the", "chip, no wiring"),
        notes=("Read-only: the profile exports no action, so there is nothing to stop.",),
    ),
    Sample(
        "esp32/tcp-route",
        C3,
        "TCP adds no wiring: the reed contact is still the only part you wire",
        "",
        rows=(
            Row(
                "GPIO4",
                "sense",
                (
                    El("NO", 470, ("dry reed contact, NO",), match=("reed contact",)),
                    El("GND", 540, below=("board GND",), match=("GND",)),
                ),
                gap=88,
                note=PULL_UP,
            ),
            Row(
                "GPIO9",
                "sense",
                (
                    El(
                        "BOX",
                        300,
                        w=290,
                        lines=(("th", "BOOT button, on the board"), ("ts", "pairing, after boot")),
                        dash=True,
                        match=("BOOT button",),
                    ),
                ),
                gap=80,
            ),
            Row(
                "USB",
                "supply",
                (
                    El(
                        "BOX",
                        364,
                        w=290,
                        lines=(("th", "Pair over USB serial"), ("ts", "Then use Wi-Fi TCP")),
                        match=("host data cable",),
                    ),
                ),
            ),
        ),
        onboard=("die temperature", "sensor: inside the", "chip, no wiring"),
        notes=(
            "Read-only: the profile exports no action, so there is nothing to stop. After serial "
            "pairing the same authenticated frames run over Wi-Fi TCP; the radio is inside the "
            "board and adds no wire.",
        ),
    ),
    Sample(
        "esp32/cyberbrick-core",
        CYBERBRICK,
        "Interrupt the sole USB supply to cut all power to the bare core",
        FIRST_ESP32,
        rows=(
            Row(
                "GPIO8",
                "sense",
                (
                    El(
                        "BOX",
                        300,
                        w=250,
                        lines=(("th", "Onboard WS2812"), ("ts", "stock wiring")),
                        dash=True,
                        match=("WS2812",),
                    ),
                ),
                gap=74,
            ),
            Row(
                "GPIO9",
                "sense",
                (
                    El(
                        "BOX",
                        300,
                        w=250,
                        lines=(("th", "Onboard button"), ("ts", "a firmware stop: it latches")),
                        dash=True,
                        match=("button",),
                    ),
                ),
                gap=92,
            ),
            Row(
                "USB-C VBUS",
                "load",
                (
                    El(
                        "NC",
                        374,
                        ("series contact", "normally closed"),
                        match=("latching series power",),
                        label_dx=-36,
                    ),
                    El(
                        "BOX",
                        410,
                        w=230,
                        lines=(("th", "USB cable from host"), ("ts", "the sole supply")),
                        match=("sole supply",),
                    ),
                ),
                gap=134,
            ),
            Row(
                "VBAT",
                "supply",
                (
                    El(
                        "NOCONN",
                        BOARD_X1 + 24,
                        match=("leave disconnected",),
                    ),
                ),
            ),
        ),
        callout=("USB-C VBUS", 236, 40, ("The latching power stop is", *FIRMWARE_FREE)),
        notes=(
            "Leave VBAT disconnected (X): no other supply. Keep the receiver, motors, servos and "
            "every attachment off the core. Unplugging the cable at the core also cuts all "
            "power. A powered WS2812 can keep its last colour across a reset.",
            SAFETY_NOTE,
        ),
        stop="A latching series contact in the sole USB supply is the only part that does not "
        "depend on firmware; the onboard button is a firmware stop that latches, and VBAT "
        "stays disconnected.",
    ),
)
