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
    notes: tuple[str, ...] = ()
    stop: str = ""  # for acting samples: how the stop is wired, for the alt text
    first_y: float = 0  # extra space above the first net, for a module title
    enable: tuple[str, float, str, str] = ("", 0, "", "")  # pin, x, box above, box below
    link_left: bool = False  # put the mechanical link's label on its left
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


def wrap(s: str, style: str, width: float) -> list[str]:
    lines: list[str] = []
    for word in s.split():
        if lines and text_width(f"{lines[-1]} {word}", style) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def draw(s: Sample) -> Fig:
    pins = s.pins()
    by_name = {str(p["pin"]): p for p in pins}
    rows = "; ".join(
        f"{p['pin']}, {p['direction']}, {voltage(p)}: {p['connects_to']}" for p in pins
    )
    f = Fig(
        s.name,
        s.title,
        f"{s.title}. {BANNER}. A schematic for the {s.path} sample: the {s.board} on the left "
        "shows only the pins used, and each pin's net runs right through its parts. A heavy "
        "line carries load current; a thin line is a sense, signal or supply net. Pins: "
        f"{rows}. " + (f"{s.stop} " if s.stop else "") + " ".join(s.notes) + " Pins and "
        f"voltages are scripted, from examples/{s.path}/wiring.json; none has been checked on "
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
        f.text(s.board_x1 + 8, yy - 12, f"{word} · {voltage(p)}", "tr")
        if r.note:
            f.text(s.board_x1 + 8, yy + 14, r.note, "tr")
        ends = [
            (s.module.x if e.kind == "MOD" and s.module else e.x)
            for e in r.els
            if e.kind not in ("PD", "NOCONN", "THRU")
        ]
        if ends:
            gaps = sorted((e.x, e.x + e.w) for e in r.els if e.kind in ("BOX", "THRU"))
            x = float(s.board_x1)
            for g0, g1 in gaps:
                f.wire([(x, yy), (g0, yy)], colour, heavy=heavy)
                x = g1
            if max(ends) > x:
                f.wire([(x, yy), (max(ends), yy)], colour, heavy=heavy)
            f.mark(s.board_x1, yy, "dot", colour)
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
                f.text(e.x, yy - 28 - 18 * i, ln, "tn", "middle")
            dy = 36 if e.kind == "GND" else 22
            for i, ln in enumerate(e.below):
                f.text(e.x, yy + dy + 18 * i, ln, "tn", "middle")
    for a, b, label in s.links:
        (xa, ya), (xb, yb) = tags[a], tags[b]
        f.line(xa, ya + 8, xb, yb - 8, "co-l", dash=True)
        if s.link_left:
            f.text(xa - 10, (ya + yb) / 2, label, "tc", "end", fg="co-t")
        else:
            f.text(xa + 10, (ya + yb) / 2, label, "tc", fg="co-t")
    pin, ex, up, down = s.enable
    if pin:
        f.wire([(ex, rects[up][3]), (ex, rects[down][1])], "co-l")
        f.mark(ex, ys[pin], "dot", "co-l")
        f.text(ex - 8, rects[up][3] + 14, "enable", "tr", "end")
    pin, cx, dy, lines = s.callout
    if pin:
        for i, ln in enumerate(lines):
            f.text(cx, ys[pin] + dy + 18 * i, ln, "tn", fg="co-t")

    yb = bottom + 30
    for note in (
        *s.notes,
        f"Pins and voltages are scripted, from examples/{s.path}/wiring.json; "
        "none has been checked on a board.",
    ):
        for ln in wrap(note, "tn", W - 48):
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

BOARDS: tuple[Sample, ...] = (
    Sample(
        "pico/enviro-monitor",
        PICO,
        "The Enviro+ plugs straight onto the Pico header: five pins, no outputs",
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
                gap=100,
            ),
            Row(
                "GP10",
                "sense",
                (
                    El("BTN", 300, below=("local button",), match=("button",)),
                    El("NET", 340, ("3V3",)),
                ),
                gap=80,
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
            "Read-only: nothing to stop. Power the probe from 3V3 only if it is rated for the "
            "Pico rail. Carrier revisions wire the ADC differently: find your actual connector.",
        ),
    ),
    Sample(
        "pico/led-pulse-with-stop",
        PICO,
        "Opening stop contact A breaks the LED current without firmware",
        FIRST_PICO,
        rows=(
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
                        below=("local button, NO:", "reset; press for a pulse"),
                        match=("normally open",),
                    ),
                    El("NET", 500, ("3V3",)),
                ),
                gap=78,
                note=PULL_DOWN,
            ),
            Row("3V3 OUT", "supply", (El("NET", 500, ("3V3",)),), gap=56),
            Row(
                "GND",
                "supply",
                (El("GND", 530, below=("common return",), match=("return",)),),
            ),
        ),
        links=(("A", "B", "one latching stop"),),
        callout=("GP15", 560, -36, ("Contact A is", *FIRMWARE_FREE)),
        notes=(
            "A and B are two poles of one latching stop: A carries the LED current; B only "
            "tells the firmware, which latches until the owner resets it by hand.",
            SAFETY_NOTE,
        ),
        stop="Stop contact A is in series with the LED current, the only part that does not "
        "depend on firmware; stop contact B, a separate pole of the same latching stop, only "
        "tells the firmware to latch.",
    ),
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
                    El("BTN", 380, below=("owner button, NO",), match=("momentary owner control",)),
                    El("NET", 420, ("3V3",)),
                ),
                gap=84,
                note=PULL_DOWN,
            ),
            Row(
                "GP15",
                "sense",
                (
                    El("PD", 380, ("left",), below=("pull-down",), match=("external pull-down",)),
                    El("MOD", 0, ("gate enable",), match=("normally-off", "bus gate")),
                ),
                gap=96,
            ),
            Row(
                "GP16",
                "sense",
                (
                    El(
                        "NC",
                        380,
                        below=("contact B, NC:", "sense only"),
                        match=("normally closed stop-sense pole",),
                        tag="B",
                    ),
                    El("NET", 420, ("3V3",)),
                ),
                gap=96,
                note=PULL_DOWN,
            ),
            Row(
                "GP17 / GP18 / GP19",
                "sense",
                (El("MOD", 0, ("APA102 bus",), match=("APA102", "isolated")),),
                gap=64,
            ),
            Row(
                "3V3 / GND",
                "supply",
                (El("MOD", 0, ("expander supply",), match=("expander power",)),),
                gap=124,
            ),
            Row(
                "VBUS",
                "load",
                (
                    El(
                        "NC",
                        380,
                        ("contact A, NC",),
                        match=("normally closed series stop",),
                        tag="A",
                    ),
                    El(
                        "BOX",
                        450,
                        w=70,
                        lines=(("ts", "load"), ("ts", "switch")),
                        match=("normally-off load switch",),
                    ),
                    El("MOD", 0, ("light rail",), match=("base VBUS",)),
                ),
            ),
        ),
        module=Module(("RGB Keypad Base", "TCA9555 · APA102"), 540),
        links=(("B", "A", "one latching stop"),),
        board_x1=208,
        callout=("VBUS", 226, -82, ("Contact A is", *FIRMWARE_FREE)),
        notes=(
            "A and B are two poles of one latching stop: A carries the light rail's current "
            "from the sole USB supply; B only tells the firmware, which latches. GP15 enables "
            "the load switch and the APA102 isolation; the pull-down holds it off.",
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
                        340,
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
                    El("GND", 540, match=("GND",)),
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
                        340,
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
                    El("GND", 540, match=("GND",)),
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
                        340,
                        w=290,
                        lines=(("th", "Host USB cable"), ("ts", "serial pairing, supply")),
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
                    El("NC", 330, ("series power contact",), match=("latching series power",)),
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
                        below=("no connection",),
                        match=("leave disconnected",),
                    ),
                ),
            ),
        ),
        callout=("USB-C VBUS", 236, 40, ("Latching; opens all power:", *FIRMWARE_FREE)),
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
