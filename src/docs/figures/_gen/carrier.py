"""The PicoBricks carrier on the owner's Pico H, from the pin map checked on that board.

Unlike the wiring figures, this one is not candidate wiring from a sample's wiring.json: it is
the pin map the owner's first real board session confirmed on 27 November 2026, with what that
session did on each pin. A part the session never touched says so, and the motor driver on the
I2C bus is marked never addressed. Pin numbers and I2C addresses are not measurements, so the
figure states no number with a unit.
"""

from __future__ import annotations

from dataclasses import dataclass

from kit import Fig
from wiring import wrap

NAME = "picobricks-carrier"
TITLE = "The PicoBricks carrier gives each part its own Pico pin; one bus carries three devices"
BOARD = "Raspberry Pi Pico H on the PicoBricks carrier"
VERIFIED = "Pin map checked on the owner's board, 27 November 2026 (real)"

W = 720
BOARD_X0, BOARD_X1 = 24, 150
PART_X, PART_W = 232, 190
STATE_X = PART_X + PART_W + 14


@dataclass(frozen=True)
class Pin:
    pin: str
    part: str
    detail: str  # what the part is or how it is wired
    state: str  # what the real session did with it
    tone: str  # sense, act or infra (untouched)
    dash: bool = False  # a part the session never drove or never reached


@dataclass(frozen=True)
class Group:
    title: str
    pins: tuple[Pin, ...]


GROUPS: tuple[Group, ...] = (
    Group(
        "Analogue inputs",
        (
            Pin("GP26", "Potentiometer", "ADC0", "read", "sense"),
            Pin("GP27", "Light sensor (LDR)", "ADC1", "read", "sense"),
            Pin("GP28", "Soil probe socket", "ADC2", "not reaching GP28 yet", "infra", dash=True),
        ),
    ),
    Group(
        "Digital inputs",
        (
            Pin("GP10", "Button", "active-high", "read", "sense"),
            Pin("GP0", "IR receiver", "idles high", "not used", "infra", dash=True),
        ),
    ),
    Group(
        "Outputs",
        (
            Pin("GP7", "Red LED", "benign", "driven", "act"),
            Pin("GP20", "Buzzer", "passive", "driven", "act"),
            Pin("GP6", "RGB pixel (WS2812)", "one pixel", "not driven", "infra", dash=True),
            Pin("GP12", "Relay", "switches a load", "not driven", "infra", dash=True),
        ),
    ),
)
I2C = (Pin("GP4", "SDA", "", "", "sense"), Pin("GP5", "SCL", "", "", "sense"))
DEVICES = (
    ("SHTC3", "0x70", "humidity sensor", "read", "sense", False),
    ("OLED", "0x3C", "status screen", "driven", "act", False),
    ("Motor driver", "0x22", "moving parts", "never addressed", "infra", True),
)
NET = {"sense": "te-l", "act": "co-l", "infra": "line"}
STATE = {"sense": "te-t", "act": "co-t", "infra": "ink2"}
NOTES = (
    "The session ran a RAM-only script under MicroPython v1.29: nothing was written to the "
    "board's flash. Every part marked read or driven worked on its pin.",
    "The soil probe's signal does not yet reach GP28; that is still being diagnosed. The relay "
    "and the RGB pixel were not driven, and no I2C scan ran, so the motor driver was never "
    "addressed. Keep motors, servos and mains wiring off the carrier.",
)


def rows() -> list[Pin]:
    return [p for g in GROUPS for p in g.pins]


def alt() -> str:
    parts = "; ".join(f"{p.pin}, {p.part} ({p.detail}): {p.state}" for p in rows())
    devices = "; ".join(f"{name} at {addr}: {state}" for name, addr, _, state, _, _ in DEVICES)
    return (
        f"{TITLE}: the pin map checked on the owner's board on 27 November 2026 (real), with "
        f"what the first session did on each pin. {parts}; I2C0 on GP4 (SDA) and GP5 (SCL) "
        f"carries {devices}."
    )


def draw() -> Fig:
    f = Fig(NAME, TITLE, alt() + " " + " ".join(NOTES))
    y = f.headline(TITLE)
    f.box(24, y + 2, W - 48, 34, "sense", [("th", VERIFIED)], pitch=18)
    top = y + 54
    pitch, head = 40, 30
    yy = top + 62
    placed: list[tuple[Pin, float]] = []
    heads: list[tuple[str, float]] = []
    for g in GROUPS:
        heads.append((g.title, yy))
        yy += head
        for p in g.pins:
            placed.append((p, yy))
            yy += pitch
        yy += 6
    heads.append(("Shared I2C0 bus · dots mark connections", yy))
    yy += head
    sda, scl = yy, yy + pitch
    bottom = scl + 30
    f.rect(BOARD_X0, top, BOARD_X1 - BOARD_X0, bottom - top, "gr-f", "gr-s")
    cx = (BOARD_X0 + BOARD_X1) / 2
    for i, ln in enumerate(("Pico H", "on the", "PicoBricks", "carrier")):
        f.text(cx, top + 18 + 18 * i, ln, "th" if i == 0 else "tr", "middle", "gr-t", "gr-f")
    for title, hy in heads:
        f.text(BOARD_X1 + 14, hy, title, "tz")
    for p, py in placed:
        colour = NET[p.tone]
        f.text(BOARD_X1 - 8, py, p.pin, "tp", "end", "gr-t", "gr-f", cls="pin")
        if p.pin == "GP28":
            mid = (BOARD_X1 + PART_X) / 2
            f.wire([(BOARD_X1, py), (mid - 12, py)], colour, dash=True)
            f.mark(mid, py, "cross", "co-l")
            f.wire([(mid + 12, py), (PART_X, py)], colour, dash=True)
        else:
            f.wire([(BOARD_X1, py), (PART_X, py)], colour)
        f.mark(BOARD_X1, py, "dot", colour)
        tone = p.tone
        f.box(
            PART_X,
            py - 17,
            PART_W,
            34,
            tone,
            [("ts", p.part)],
            align="start",
            dash=p.dash,
            shape="square",
        )
        f.text(STATE_X, py - 8, p.state, "tc", fg=STATE[p.tone])
        f.text(STATE_X, py + 10, p.detail, "tr")
    # Each device taps both wires. A gap in the SDA drop crosses SCL without a join.
    dev_x, dev_w = PART_X, 144
    bus_end = dev_x + (dev_w + 16) * (len(DEVICES) - 1) + dev_w / 2
    for name, py in (("SDA", sda), ("SCL", scl)):
        pin = "GP4" if name == "SDA" else "GP5"
        f.text(BOARD_X1 - 8, py, pin, "tp", "end", "gr-t", "gr-f", cls="pin")
        f.wire([(BOARD_X1, py), (bus_end + (-12 if name == "SDA" else 12), py)], "te-l")
        f.mark(BOARD_X1, py, "dot", "te-l")
        f.text(BOARD_X1 + 14, py - 12, name, "tr")
    y0 = scl + 30
    for i, (name, addr, what, state, tone, dash) in enumerate(DEVICES):
        dx = dev_x + i * (dev_w + 16)
        data, clock = dx + dev_w / 2 - 12, dx + dev_w / 2 + 12
        f.wire([(data, sda), (data, scl - 5)], "te-l")
        f.wire([(data, scl + 5), (data, y0)], "te-l")
        f.wire([(clock, scl), (clock, y0)], "te-l")
        f.mark(data, sda, "dot", "te-l")
        f.mark(clock, scl, "dot", "te-l")
        f.box(
            dx,
            y0,
            dev_w,
            60,
            tone,
            [("ts", name), ("tm", addr)],
            dash=dash,
            shape="square",
        )
        f.text(dx + dev_w / 2, y0 + 78, state, "tc", "middle", fg=STATE[tone])
        f.text(dx + dev_w / 2, y0 + 96, what, "tr", "middle")
    yb = y0 + 136
    for note in NOTES:
        for ln in wrap(note, "tn", W - 48):
            f.text(24, yb, ln, "tn")
            yb += 20
        yb += 4
    return f
