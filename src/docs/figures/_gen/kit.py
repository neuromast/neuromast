"""A small figure kit: boxes, zones, arrows and text, written as one SVG per theme.

Pure standard library and deterministic. Each figure is drawn once with colour tokens; a theme
maps every token to a hex value, so the light and dark files differ only in colour values. The
palette follows the guidebook kit (guidebook/diagrams/kit.css): teal for sensing and facts,
coral for acting and limits, purple for the agent, pink for outcomes and receipts, gray for
infrastructure.

`Fig.problems()` lists layout and contrast faults: text outside the canvas, text that overflows
its box or overlaps other text or boxes, arrows that cross a box or a label, type below 12 px,
and text or lines below the WCAG contrast thresholds in either theme.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from itertools import pairwise

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#FFFFFF",
        "ink": "#1F1E1D",
        "ink2": "#5F5E5A",
        "line": "#7A7972",
        "zone": "#8F8D86",
        "te-f": "#E1F5EE",
        "te-s": "#0F6E56",
        "te-t": "#085041",
        "te-u": "#0F6E56",
        "te-l": "#16805F",
        "co-f": "#FAECE7",
        "co-s": "#993C1D",
        "co-t": "#712B13",
        "co-u": "#993C1D",
        "co-l": "#C4501F",
        "pu-f": "#EEEDFE",
        "pu-s": "#534AB7",
        "pu-t": "#3C3489",
        "pu-u": "#534AB7",
        "pu-l": "#6A61D0",
        "pk-f": "#FBEAF0",
        "pk-s": "#993556",
        "pk-t": "#72243E",
        "pk-u": "#993556",
        "pk-l": "#C2416C",
        "gr-f": "#F1EFE8",
        "gr-s": "#7A7972",
        "gr-t": "#444441",
        "gr-u": "#5F5E5A",
    },
    "dark": {
        "bg": "#262624",
        "ink": "#F0EEE6",
        "ink2": "#C2C0B6",
        "line": "#A3A198",
        "zone": "#8A887F",
        "te-f": "#0B4A3C",
        "te-s": "#5DCAA5",
        "te-t": "#E1F5EE",
        "te-u": "#9FE1CB",
        "te-l": "#5DCAA5",
        "co-f": "#64280F",
        "co-s": "#F0997B",
        "co-t": "#FAECE7",
        "co-u": "#F5C4B3",
        "co-l": "#F0997B",
        "pu-f": "#383180",
        "pu-s": "#AFA9EC",
        "pu-t": "#EEEDFE",
        "pu-u": "#CECBF6",
        "pu-l": "#AFA9EC",
        "pk-f": "#6A2139",
        "pk-s": "#ED93B1",
        "pk-t": "#FBEAF0",
        "pk-u": "#F4C0D1",
        "pk-l": "#ED93B1",
        "gr-f": "#3C3C39",
        "gr-s": "#B4B2A9",
        "gr-t": "#F1EFE8",
        "gr-u": "#D3D1C7",
    },
}

# Tone name -> token prefix. "page" draws a box on the page colour with an ink outline.
TONES = {"sense": "te", "act": "co", "agent": "pu", "out": "pk", "infra": "gr"}

# Text styles: (font size, weight, mono).
STYLES: dict[str, tuple[float, int, bool]] = {
    "h": (20, 600, False),  # the message title
    "th": (16, 600, False),  # node title: a primary label
    "ts": (14, 400, False),  # node detail: a secondary label
    "tz": (14, 600, False),  # boundary, lane and axis labels
    "tn": (14, 400, False),  # connector labels and notes
    "tc": (14, 600, False),  # an emphasised connector label, such as a stop or outcome
    "tr": (12, 400, False),  # optional reference text, such as scope and source
    "tm": (13, 400, True),  # identifiers
    "tp": (14, 600, True),  # pin names on a board edge
}
MIN_FONT_PX = 12

# Helvetica advance widths (per 1000 em) for ASCII 32..126, padded for system fonts below.
_HELV = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 "
    "556 556 556 556 556 556 556 556 556 556 278 278 584 584 584 556 "
    "1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 "
    "667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 "
    "333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 "
    "556 556 333 500 278 556 500 722 500 500 500 334 260 334 584"
)
_WIDTHS = {chr(32 + i): int(w) for i, w in enumerate(_HELV.split())}
_WIDTHS.update({"·": 278, "→": 1000, "←": 1000, "↓": 1000, "—": 1000, "…": 1000})
_WIDTHS.update({"≤": 584, "Ω": 768})


def text_width(s: str, style: str) -> float:
    """A safe overestimate of the rendered width, in px."""
    size, weight, mono = STYLES[style]
    if mono:
        return len(s) * 0.62 * size
    w = sum(_WIDTHS.get(c, 600) for c in s) / 1000 * size
    return w * (1.16 if weight >= 600 else 1.10)


def _lum(hex_colour: str) -> float:
    def channel(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    """The WCAG 2 contrast ratio of two #RRGGBB colours."""
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


Rect = tuple[float, float, float, float]  # x0, y0, x1, y1


def _hit(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _num(v: float) -> str:
    return f"{round(v, 2):g}"


@dataclass
class _Text:
    rect: Rect
    text: str
    fg: str
    bg: str
    owner: int | None  # index of the box that holds it


@dataclass
class _Box:
    rect: Rect
    name: str


@dataclass
class Fig:
    """One figure, drawn once in tokens and rendered per theme."""

    name: str
    title: str
    desc: str
    width: int = 720
    height: int = 0
    els: list[str] = field(default_factory=lambda: [])
    texts: list[_Text] = field(default_factory=lambda: [])
    boxes: list[_Box] = field(default_factory=lambda: [])
    segs: list[tuple[tuple[float, float], tuple[float, float], str]] = field(
        default_factory=lambda: []
    )
    lines_used: set[str] = field(default_factory=lambda: set())
    heads: set[str] = field(default_factory=lambda: set())
    faults: list[str] = field(default_factory=lambda: [])

    # -- primitives -------------------------------------------------------------------------

    def text(
        self,
        x: float,
        y: float,
        s: str,
        style: str = "ts",
        anchor: str = "start",
        fg: str = "",
        bg: str = "bg",
        owner: int | None = None,
        cls: str = "",
    ) -> None:
        """Text whose vertical centre is at y; `cls` tags it for tests, such as a pin name."""
        size, weight, mono = STYLES[style]
        fg = fg or ("ink" if style in ("h", "th") else "ink2")
        w = text_width(s, style)
        x0 = {"start": x, "middle": x - w / 2, "end": x - w}[anchor]
        self.texts.append(_Text((x0, y - size * 0.6, x0 + w, y + size * 0.6), s, fg, bg, owner))
        attrs = [f'x="{_num(x)}"', f'y="{_num(y + size * 0.35)}"', f'font-size="{_num(size)}"']
        if weight != 400:
            attrs.append(f'font-weight="{weight}"')
        if mono:
            attrs.append(f'font-family="{html.escape(MONO)}"')
        if anchor != "start":
            attrs.append(f'text-anchor="{anchor}"')
        if "  " in s:
            attrs.append('xml:space="preserve"')
        attrs.append(f'fill="@{fg}@"')
        if cls:
            attrs.append(f'class="{cls}"')
        self.els.append(f"<text {' '.join(attrs)}>{html.escape(s, quote=False)}</text>")

    def heading(self, s: str, y: float = 26) -> None:
        self.text(24, y, s, "h")

    def headline(self, s: str, y: float = 30) -> float:
        """The message title, wrapped to the canvas; returns the y below it."""
        # Linux fallback faces such as DejaVu Sans have wider bold capitals
        # than Helvetica. Reserve room, then balance two-line titles.
        available = (self.width - 48) * 0.86
        words = s.split()
        lines: list[str] = []
        for word in words:
            if lines and text_width(f"{lines[-1]} {word}", "h") <= available:
                lines[-1] += f" {word}"
            else:
                lines.append(word)
        if len(lines) == 2:
            splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]

            # Prefer a slightly longer first line and complete clauses when possible.
            def score(pair: tuple[str, str]) -> float:
                left, right = pair
                widths = text_width(left, "h"), text_width(right, "h")
                if max(widths) > available:
                    return float("inf")
                return abs(widths[0] - widths[1] * 1.12) - 90 * left.endswith((",", ":", ";"))

            lines = list(min(splits, key=score))
        for i, ln in enumerate(lines):
            self.text(24, y + 26 * i, ln, "h")
        return y + 26 * (len(lines) - 1) + 24

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        tone: str,
        lines: list[tuple[str, str]],
        align: str = "middle",
        dash: bool = False,
        pitch: float = 20,
        heavy: bool = False,
        shape: str = "round",
    ) -> int:
        """A node with lines of (style, text), centred vertically.

        The shape carries the role so colour is never the only cue: "capsule" for the agent,
        "square" for the gateway, "double" for the authority service, "clip" (a clipped
        corner) for a device or worker, and "round" for anything else.
        """
        bid = len(self.boxes)
        self.boxes.append(_Box((x, y, x + w, y + h), lines[0][1] if lines else f"box {bid}"))
        p = TONES[tone]
        stroke = f"@{p}-s@"
        extra = ' stroke-dasharray="5 4"' if dash else ""
        sw = 2.5 if heavy else 1.25
        paint = f'fill="@{p}-f@" stroke="{stroke}" stroke-width="{sw}"{extra}'
        if shape == "clip":
            c = 14
            d = (
                f"M{_num(x)} {_num(y)} L{_num(x + w - c)} {_num(y)} L{_num(x + w)} {_num(y + c)} "
                f"L{_num(x + w)} {_num(y + h)} L{_num(x)} {_num(y + h)} Z"
            )
            self.els.append(f'<path d="{d}" {paint}/>')
        else:
            rx = {"square": 0, "capsule": h / 2, "double": 2}.get(shape, 8)
            self.els.append(
                f'<rect x="{_num(x)}" y="{_num(y)}" width="{_num(w)}" height="{_num(h)}" '
                f'rx="{_num(rx)}" {paint}/>'
            )
            if shape == "double":
                self.els.append(
                    f'<rect x="{_num(x + 4)}" y="{_num(y + 4)}" width="{_num(w - 8)}" '
                    f'height="{_num(h - 8)}" rx="1" fill="none" stroke="{stroke}" '
                    'stroke-width="1.25"/>'
                )
        self.lines_used.add(f"{p}-s|{p}-f")
        inset = h / 2 if shape == "capsule" else 0
        cx = x + w / 2 if align == "middle" else x + 12 + inset
        anchor = "middle" if align == "middle" else "start"
        n = len(lines)
        for i, (style, s) in enumerate(lines):
            yy = y + h / 2 + (i - (n - 1) / 2) * pitch
            fg = f"{p}-t" if style in ("th", "h") else f"{p}-u"
            self.text(cx, yy, s, style, anchor, fg=fg, bg=f"{p}-f", owner=bid)
            if text_width(s, style) > w - 16 - inset:
                self.faults.append(f'text too wide for its box: "{s}"')
            if abs(yy - y) < 10 or abs(y + h - yy) < 10:
                self.faults.append(f'text too close to its box edge: "{s}"')
        return bid

    def diamond(self, cx: float, cy: float, w: float, h: float, lines: list[str]) -> int:
        """A decision: a diamond with its question inside."""
        bid = len(self.boxes)
        # The text sits in the inner rectangle, which is what the overlap checks use.
        self.boxes.append(_Box((cx - w / 4, cy - h / 4, cx + w / 4, cy + h / 4), lines[0]))
        d = (
            f"M{_num(cx)} {_num(cy - h / 2)} L{_num(cx + w / 2)} {_num(cy)} "
            f"L{_num(cx)} {_num(cy + h / 2)} L{_num(cx - w / 2)} {_num(cy)} Z"
        )
        self.els.append(f'<path d="{d}" fill="@gr-f@" stroke="@gr-s@" stroke-width="1.25"/>')
        self.lines_used.add("gr-s|gr-f")
        n = len(lines)
        for i, s in enumerate(lines):
            yy = cy + (i - (n - 1) / 2) * 18
            self.text(cx, yy, s, "ts", "middle", fg="gr-u", bg="gr-f", owner=bid)
            if text_width(s, "ts") > w * 0.62:
                self.faults.append(f'text too wide for its diamond: "{s}"')
        return bid

    def person(self, cx: float, top: float, tone: str = "out") -> None:
        """A person glyph, for the owner: a head over shoulders, 40 px tall."""
        p = TONES[tone]
        self.els.append(
            f'<circle cx="{_num(cx)}" cy="{_num(top + 9)}" r="9" fill="@{p}-f@" '
            f'stroke="@{p}-s@" stroke-width="1.5"/>'
        )
        self.els.append(
            f'<path d="M{_num(cx - 17)} {_num(top + 40)} Q{_num(cx - 17)} {_num(top + 21)} '
            f"{_num(cx)} {_num(top + 21)} Q{_num(cx + 17)} {_num(top + 21)} {_num(cx + 17)} "
            f'{_num(top + 40)} Z" fill="@{p}-f@" stroke="@{p}-s@" stroke-width="1.5"/>'
        )
        self.lines_used.add(f"{p}-s|bg")
        self.boxes.append(_Box((cx - 18, top, cx + 18, top + 40), "person"))

    def wire(
        self,
        pts: list[tuple[float, float]],
        colour: str = "line",
        heavy: bool = False,
        dash: bool = False,
        checked: bool = True,
    ) -> None:
        """A conductor or net with no arrowhead; heavy marks a load-current path."""
        d = "M" + " L".join(f"{_num(x)} {_num(y)}" for x, y in pts)
        extra = ' stroke-dasharray="5 4"' if dash else ""
        self.els.append(
            f'<path d="{d}" fill="none" stroke="@{colour}@" stroke-width="{3.5 if heavy else 1.5}"'
            f' stroke-linejoin="round"{extra}/>'
        )
        self.lines_used.add(f"{colour}|bg")
        if checked:
            for i in range(len(pts) - 1):
                self.segs.append((pts[i], pts[i + 1], "wire:" + colour))

    def symbol(self, kind: str, x: float, y: float, colour: str = "line") -> None:
        """A schematic symbol on a horizontal net, centred at (x, y), 40 px wide.

        resistor (IEC box), led (anode on the left), nc and no (contacts), button (a push
        contact, normally open), gnd (a ground at the end of a net), noconn (an X).
        """
        c = f"@{colour}@"
        s = f'stroke="{c}" stroke-width="2" fill="none"'
        bgc = "@bg@"
        if kind == "resistor":
            self.els.append(
                f'<rect x="{_num(x - 16)}" y="{_num(y - 6)}" width="32" height="12" '
                f'fill="{bgc}" stroke="{c}" stroke-width="2"/>'
            )
        elif kind == "led":
            self.els.append(
                f'<path d="M{_num(x - 9)} {_num(y - 10)} L{_num(x + 9)} {_num(y)} '
                f'L{_num(x - 9)} {_num(y + 10)} Z" fill="{c}"/>'
            )
            self.els.append(f'<path d="M{_num(x + 10)} {_num(y - 11)} V{_num(y + 11)}" {s}/>')
            for dx in (0, 7):
                self.els.append(
                    f'<path d="M{_num(x + 1 + dx)} {_num(y - 13)} l6 -7 m-4 0 h4 v4" '
                    f'stroke="{c}" stroke-width="1.5" fill="none"/>'
                )
        elif kind in ("nc", "no", "button"):
            self.els.append(
                f'<rect x="{_num(x - 14)}" y="{_num(y - 3)}" width="28" height="6" fill="{bgc}"/>'
            )
            if kind == "nc":  # bridge touches both terminals in the released position
                self.els.append(
                    f'<path class="closed-contact" d="M{_num(x - 14)} {_num(y)} v-8 h28 v8" '
                    f'stroke="{c}" stroke-width="3" fill="none"/>'
                )
            elif kind == "no":  # the blade rests open
                self.els.append(
                    f'<path d="M{_num(x - 14)} {_num(y)} L{_num(x + 13)} {_num(y - 11)}" {s}/>'
                )
            else:  # a push button: a bar held above both terminals
                self.els.append(
                    f'<path d="M{_num(x - 16)} {_num(y - 9)} H{_num(x + 16)} '
                    f'M{_num(x)} {_num(y - 9)} V{_num(y - 17)}" {s}/>'
                )
            for tx in (x - 14, x + 14):
                self.els.append(f'<circle cx="{_num(tx)}" cy="{_num(y)}" r="4" fill="{c}"/>')
        elif kind == "gnd":
            self.els.append(
                f'<path d="M{_num(x)} {_num(y)} V{_num(y + 8)} M{_num(x - 11)} {_num(y + 8)} '
                f"H{_num(x + 11)} M{_num(x - 7)} {_num(y + 13)} H{_num(x + 7)} "
                f'M{_num(x - 3)} {_num(y + 18)} H{_num(x + 3)}" {s}/>'
            )
        elif kind == "noconn":
            self.els.append(
                f'<path d="M{_num(x - 6)} {_num(y - 6)} L{_num(x + 6)} {_num(y + 6)} '
                f'M{_num(x - 6)} {_num(y + 6)} L{_num(x + 6)} {_num(y - 6)}" '
                f'stroke="{c}" stroke-width="2.5" fill="none"/>'
            )
        self.lines_used.add(f"{colour}|bg")

    def zone(self, x: float, y: float, w: float, h: float, label: str = "") -> None:
        """A dashed boundary, such as a machine or an account, with its label inside."""
        self.els.append(
            f'<rect x="{_num(x)}" y="{_num(y)}" width="{_num(w)}" height="{_num(h)}" rx="10" '
            'fill="none" stroke="@zone@" stroke-width="1.25" stroke-dasharray="6 4"/>'
        )
        self.lines_used.add("zone|bg")
        # A zone surrounds boxes but its border must never cut through their labels.
        corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
        self.segs.extend((a, b, "zone") for a, b in pairwise(corners))
        if label:
            self.text(x + 12, y + 16, label, "tz")

    def rect(self, x: float, y: float, w: float, h: float, fill: str, stroke: str = "") -> None:
        """A plain filled rectangle, for timeline bars."""
        s = f' stroke="@{stroke}@" stroke-width="1"' if stroke else ""
        self.els.append(
            f'<rect x="{_num(x)}" y="{_num(y)}" width="{_num(w)}" height="{_num(h)}" '
            f'fill="@{fill}@"{s}/>'
        )
        if stroke:
            self.lines_used.add(f"{stroke}|bg")

    def arrow(
        self,
        pts: list[tuple[float, float]],
        tone: str = "",
        dash: bool = False,
        head: bool = True,
        heavy: bool = False,
        tail: bool = False,
    ) -> None:
        """A polyline connector; the head points at the last point, a tail head at the first."""
        colour = f"{TONES[tone]}-l" if tone else "line"
        d = "M" + " L".join(f"{_num(x)} {_num(y)}" for x, y in pts)
        attrs = [f'd="{d}"', 'fill="none"', f'stroke="@{colour}@"']
        attrs.append(f'stroke-width="{3.5 if heavy else 1.5}"')
        if dash:
            attrs.append('stroke-dasharray="5 4"')
        mid = f"ahh-{colour}" if heavy else f"ah-{colour}"
        if head or tail:
            self.heads.add(mid)
        if head:
            attrs.append(f'marker-end="url(#{mid})"')
        if tail:
            attrs.append(f'marker-start="url(#{mid})"')
        self.els.append(f"<path {' '.join(attrs)}/>")
        self.lines_used.add(f"{colour}|bg")
        for i in range(len(pts) - 1):  # itertools.pairwise needs Python 3.10
            self.segs.append((pts[i], pts[i + 1], colour))

    def line(
        self, x1: float, y1: float, x2: float, y2: float, colour: str = "line", dash: bool = False
    ) -> None:
        """A plain line with no head, such as a tick or a time marker."""
        extra = ' stroke-dasharray="3 3"' if dash else ""
        self.els.append(
            f'<line x1="{_num(x1)}" y1="{_num(y1)}" x2="{_num(x2)}" y2="{_num(y2)}" '
            f'stroke="@{colour}@" stroke-width="1.5"{extra}/>'
        )
        self.lines_used.add(f"{colour}|bg")
        self.segs.append(((x1, y1), (x2, y2), colour))

    def mark(self, x: float, y: float, shape: str, colour: str) -> None:
        """A small event mark: a dot, a cross or a diamond."""
        c = f"@{colour}@"
        if shape == "dot":
            self.els.append(f'<circle cx="{_num(x)}" cy="{_num(y)}" r="4.5" fill="{c}"/>')
        elif shape == "cross":
            self.els.append(
                f'<path d="M{_num(x - 6)} {_num(y - 6)} L{_num(x + 6)} {_num(y + 6)} '
                f'M{_num(x - 6)} {_num(y + 6)} L{_num(x + 6)} {_num(y - 6)}" '
                f'stroke="{c}" stroke-width="2.5" fill="none"/>'
            )
        else:
            self.els.append(
                f'<path d="M{_num(x)} {_num(y - 6)} L{_num(x + 6)} {_num(y)} '
                f'L{_num(x)} {_num(y + 6)} L{_num(x - 6)} {_num(y)} Z" fill="{c}"/>'
            )
        self.lines_used.add(f"{colour}|bg")

    # -- output -----------------------------------------------------------------------------

    def canvas_height(self) -> int:
        bottoms = [t.rect[3] for t in self.texts] + [b.rect[3] for b in self.boxes]
        return self.height or int(max(bottoms) + 22)

    def tokens(self) -> str:
        """The figure in colour tokens; render() substitutes a theme."""
        h = self.canvas_height()
        n = self.name
        markers = [
            f'<marker id="{m}" viewBox="0 0 10 10" refX="8" refY="5" '
            f'markerUnits="userSpaceOnUse" markerWidth="{14 if m.startswith("ahh") else 10}" '
            f'markerHeight="{14 if m.startswith("ahh") else 10}" orient="auto-start-reverse">'
            f'<path d="M0 0 L10 5 L0 10 Z" fill="@{m.split("-", 1)[1]}@"/></marker>'
            for m in sorted(self.heads)
        ]
        head = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {h}" '
            f'width="{self.width}" height="{h}" role="img" '
            f'aria-labelledby="{n}-title {n}-desc" font-family="{html.escape(SANS)}">'
        )
        parts = [
            head,
            f'<title id="{n}-title">{html.escape(self.title, quote=False)}</title>',
            f'<desc id="{n}-desc">{html.escape(self.desc, quote=False)}</desc>',
        ]
        if markers:
            parts.append("<defs>" + "".join(markers) + "</defs>")
        parts.append(f'<rect width="{self.width}" height="{h}" fill="@bg@"/>')
        parts.extend(self.els)
        parts.append("</svg>")
        return "\n".join(parts) + "\n"

    def render(self, theme: str) -> str:
        palette = THEMES[theme]
        return re.sub(r"@([a-z0-9-]+)@", lambda m: palette[m.group(1)], self.tokens())

    def problems(self) -> list[str]:
        """Every layout and contrast fault; an empty list means the figure passes."""
        out = list(self.faults)
        h = self.canvas_height()
        for t in self.texts:
            x0, y0, x1, y1 = t.rect
            if x0 < 8 or x1 > self.width - 8 or y0 < 4 or y1 > h - 4:
                out.append(f'text outside the canvas: "{t.text}"')
            if t.owner is not None:
                box = self.boxes[t.owner]
                left, top, right, bottom = box.rect
                if min(x0 - left, y0 - top, right - x1, bottom - y1) < 2:
                    out.append(f'text "{t.text}" escapes the inset of box "{box.name}"')
            for i, b in enumerate(self.boxes):
                if i != t.owner and _hit(t.rect, b.rect):
                    out.append(f'text "{t.text}" overlaps box "{b.name}"')
        for i, a in enumerate(self.texts):
            for b in self.texts[i + 1 :]:
                if _hit(a.rect, b.rect):
                    out.append(f'text overlap: "{a.text}" / "{b.text}"')
        for i, a in enumerate(self.boxes):
            for b in self.boxes[i + 1 :]:
                if _hit(a.rect, b.rect):
                    out.append(f'box overlap: "{a.name}" / "{b.name}"')
        for (x1, y1), (x2, y2), _ in self.segs:
            seg = (min(x1, x2) - 0.75, min(y1, y2) - 0.75, max(x1, x2) + 0.75, max(y1, y2) + 0.75)
            for b in self.boxes:
                bx0, by0, bx1, by1 = b.rect
                if _hit(seg, (bx0 + 2, by0 + 2, bx1 - 2, by1 - 2)):
                    out.append(f'arrow {(x1, y1)}-{(x2, y2)} crosses box "{b.name}"')
            for t in self.texts:
                tx0, ty0, tx1, ty1 = t.rect
                if _hit(seg, (tx0, ty0 + 1, tx1, ty1 - 1)):
                    out.append(f'arrow {(x1, y1)}-{(x2, y2)} crosses text "{t.text}"')
        for theme, pal in THEMES.items():
            for t in self.texts:
                if contrast(pal[t.fg], pal[t.bg]) < 4.5:
                    out.append(f'{theme}: text contrast below 4.5:1: "{t.text}"')
            for pair in sorted(self.lines_used):
                fg, bg = pair.split("|")
                if contrast(pal[fg], pal[bg]) < 3:
                    out.append(f"{theme}: line {fg} below 3:1")
        if min(size for size, _, _ in STYLES.values()) < MIN_FONT_PX:
            out.append("a text style is below 12 px")
        return out
