"""The docs figures: generated, in both themes, readable, and with no unmeasured number.

The wiring figures are drawn from each board sample's wiring.json and the pipeline figures from
each Jetson sample's model.json, so these tests also check that each figure says what its file
says.
"""

import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import cast
from urllib.parse import unquote

import pytest

SRC = Path(__file__).resolve().parent.parent
FIGURES = SRC / "docs" / "figures"
BUILD = FIGURES / "_gen" / "build.py"
SVG = "{http://www.w3.org/2000/svg}"
NAMES = (
    "edge-system",
    "edge-deployment",
    "edge-freshness",
    "system",
    "request-lifecycle",
    "request-recovery",
    "loss-and-safe-state",
    "wake-path",
    "safety-four",
    "edge-model-pipeline",
    "pipeline-jetson-detect-objects",
    "pipeline-jetson-zero-shot-shelf",
    "pipeline-jetson-local-search",
    "pipeline-jetson-camera-check",
    "pipeline-jetson-read-a-label",
    "pipeline-jetson-voice-note",
    "pipeline-jetson-summarise-facts",
    "wiring-pico-enviro-monitor",
    "wiring-pico-soil-watch",
    "wiring-pico-led-pulse-with-stop",
    "wiring-pico-light-loop",
    "wiring-pico-oled-notice",
    "wiring-pico-keypad-status-board",
    "wiring-esp32-c3-button-led",
    "wiring-esp32-room-sensor",
    "wiring-esp32-tcp-route",
    "wiring-esp32-cyberbrick-core",
    "picobricks-carrier",
)
# Replaced by tables or links in the pages that embedded them.
DROPPED = ("who-holds-what", "evidence-grades", "docs-map")
EXAMPLES = SRC / "examples"
WIRING = {
    n: n.removeprefix("wiring-").replace("-", "/", 1) for n in NAMES if n.startswith("wiring-")
}
# Board samples that act: each has a stop contact that works whatever the firmware does.
ACTING = {
    "wiring-pico-led-pulse-with-stop",
    "wiring-pico-light-loop",
    "wiring-pico-oled-notice",
    "wiring-pico-keypad-status-board",
    "wiring-esp32-c3-button-led",
    "wiring-esp32-cyberbrick-core",
}
PIPELINES = {n: n.removeprefix("pipeline-jetson-") for n in NAMES if n.startswith("pipeline-")}
BANNER = "Candidate wiring, unverified: check against a photograph of your board"
FIRMWARE_FREE = "the only part that does not depend on firmware"
# Figures of a real run on the owner's equipment; each says so and claims nothing simulated.
REAL = {"picobricks-carrier"}
# Figures that show something that has run only in simulation, or on scripted inputs.
SIMULATED = set(NAMES) - REAL
THEMES = ("light", "dark")
# A number with a unit would be a measurement or a scripted value; a figure states neither.
MEASURE = re.compile(r"\d+(?:\.\d+)?\s?(?:ms|s|min|h|%|fps|Hz|V|W|mA|MiB|GiB|MB|KB|px)\b")


def entries() -> list[dict[str, object]]:
    doc = cast(dict[str, object], json.loads((FIGURES / "figures.json").read_text()))
    return cast(list[dict[str, object]], doc["figures"])


def root(name: str, theme: str) -> ET.Element:
    return ET.parse(FIGURES / f"{name}-{theme}.svg").getroot()


def visible_text(el: ET.Element) -> str:
    return " ".join("".join(t.itertext()) for t in el.iter(f"{SVG}text"))


def pins(name: str) -> list[dict[str, object]]:
    doc = cast(dict[str, object], json.loads((EXAMPLES / WIRING[name] / "wiring.json").read_text()))
    return cast(list[dict[str, object]], doc["pins"])


def voltages(name: str) -> set[str]:
    """The voltages a wiring figure may show: those its wiring.json states."""
    out: set[str] = set()
    for pin in pins(name) if name in WIRING else []:
        if "voltage_v" in pin:
            out.add(f"{float(cast(float, pin['voltage_v'])):g} V")
        if "voltage" in pin:
            out.add(str(pin["voltage"]))
    return out


def test_the_generator_check_passes() -> None:
    run = subprocess.run(
        [sys.executable, str(BUILD), "--check"], capture_output=True, text=True, check=False
    )
    assert run.returncode == 0, run.stderr


def test_figures_json_lists_each_figure_with_its_words() -> None:
    listed = entries()
    assert tuple(e["name"] for e in listed) == NAMES
    on_disk = {p.name for p in FIGURES.glob("*.svg")}
    assert on_disk == {f"{n}-{t}.svg" for n in NAMES for t in THEMES}
    for name in DROPPED:
        assert not (FIGURES / f"{name}-light.svg").exists(), name
    for e in listed:
        for key in ("message", "alt", "caption"):
            words = e[key]
            assert isinstance(words, str) and words.endswith("."), (e["name"], key)
        pages = cast(list[str], e["pages"])
        assert pages and all(p.endswith(".md") and not p.startswith("/") for p in pages)
        assert (e["light"], e["dark"]) == (f"{e['name']}-light.svg", f"{e['name']}-dark.svg")
        assert str(e["alt"]).startswith(str(e["message"]).rstrip(".")), "alt states the message"


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name", NAMES)
def test_each_figure_is_titled_text_with_no_outside_reference(name: str, theme: str) -> None:
    svg = root(name, theme)
    assert svg.tag == f"{SVG}svg"
    assert svg.get("role") == "img"
    title, desc = svg.find(f"{SVG}title"), svg.find(f"{SVG}desc")
    assert title is not None and (title.text or "").strip()
    message = next(str(e["message"]) for e in entries() if e["name"] == name)
    assert title.text == message.rstrip("."), "the SVG title is the message"
    assert desc is not None and len((desc.text or "").split()) >= 20
    assert svg.get("aria-labelledby") == f"{name}-title {name}-desc"
    texts = list(svg.iter(f"{SVG}text"))
    assert len(texts) >= 10, "labels are real SVG text"
    for t in texts:
        assert float(t.get("font-size", "0")) >= 12, "".join(t.itertext())
    for el in svg.iter():
        assert el.tag not in (f"{SVG}image", f"{SVG}foreignObject", f"{SVG}script", f"{SVG}use")
        for attr, value in el.attrib.items():
            assert not attr.endswith("href"), (el.tag, attr)
            assert "url(" not in value or value.startswith("url(#"), (el.tag, value)
    raw = (FIGURES / f"{name}-{theme}.svg").read_text()
    assert raw.count("http") == 1, "only the SVG namespace"


@pytest.mark.parametrize("name", NAMES)
def test_light_and_dark_differ_only_in_colour(name: str) -> None:
    light, dark = ((FIGURES / f"{name}-{t}.svg").read_text() for t in THEMES)
    assert light != dark
    hexes = re.compile(r"#[0-9A-Fa-f]{6}\b")
    assert hexes.sub("#", light) == hexes.sub("#", dark)


@pytest.mark.parametrize("name", NAMES)
def test_no_figure_states_a_measured_number(name: str) -> None:
    """A wiring figure may repeat the scripted voltages of its wiring.json, and nothing else."""
    words = visible_text(root(name, "light"))
    # The W in these Raspberry Pi product names designates a wireless board.
    for board in ("Pi Zero 2 W", "Pico 2 W"):
        words = words.replace(board, "")
    for v in sorted(voltages(name), key=len, reverse=True):
        words = words.replace(v, "")
    assert not MEASURE.findall(words), words


@pytest.mark.parametrize("name", sorted(SIMULATED))
def test_a_figure_of_what_ran_in_simulation_says_so(name: str) -> None:
    words = visible_text(root(name, "light")).lower()
    assert "simulated" in words or "scripted" in words


@pytest.mark.parametrize("name", sorted(REAL))
def test_a_figure_of_a_real_run_says_so_and_dates_it(name: str) -> None:
    words = visible_text(root(name, "light"))
    assert "(real)" in words and "2026" in words
    assert "simulated" not in words.lower() and BANNER not in words


def test_the_carrier_figure_marks_what_the_session_never_touched() -> None:
    words = visible_text(root("picobricks-carrier", "light"))
    pins = [
        "".join(t.itertext())
        for t in root("picobricks-carrier", "light").iter(f"{SVG}text")
        if t.get("class") == "pin"
    ]
    assert pins == [
        "GP26", "GP27", "GP28", "GP10", "GP0", "GP7", "GP20", "GP6", "GP12", "GP4", "GP5"
    ]  # fmt: skip
    for address in ("0x70", "0x3C", "0x22"):
        assert address in words
    assert "never addressed" in words and "not reaching GP28 yet" in words
    assert words.count("not driven") >= 2
    assert "Shared I2C0 bus" in words
    points = root("picobricks-carrier", "light").findall(f"{SVG}circle")
    # SDA and SCL each have a separate tap at every device, plus one Pico terminal.
    bus = points[-8:]
    assert len({point.attrib["cy"] for point in bus}) == 2
    assert len({point.attrib["cx"] for point in bus[2:]}) == 6


@pytest.mark.parametrize("name", sorted(WIRING))
def test_a_wiring_figure_shows_exactly_the_pins_in_its_wiring_json(name: str) -> None:
    drawn = ["".join(t.itertext()) for t in root(name, "light").iter(f"{SVG}text")]
    tagged = [
        "".join(t.itertext())
        for t in root(name, "light").iter(f"{SVG}text")
        if t.get("class") == "pin"
    ]
    assert tagged == [str(p["pin"]) for p in pins(name)]
    words = " ".join(drawn)
    desc = root(name, "light").find(f"{SVG}desc")
    assert desc is not None
    for pin in pins(name):
        assert str(pin["connects_to"]) in (desc.text or ""), pin["pin"]
    assert BANNER in drawn
    assert "scripted" in words and WIRING[name] + "/wiring.json" in words


@pytest.mark.parametrize("name", sorted(WIRING))
def test_only_an_acting_sample_marks_a_firmware_free_stop(name: str) -> None:
    words = visible_text(root(name, "light"))
    assert (FIRMWARE_FREE in words) == (name in ACTING)
    if name in ACTING:
        assert "sense only" in words or "firmware stop" in words


@pytest.mark.parametrize("name", sorted(ACTING))
def test_normally_closed_bridge_touches_both_terminals(name: str) -> None:
    svg = root(name, "light")
    terminals = {
        (int(c.attrib["cx"]), int(c.attrib["cy"])) for c in svg.findall(f"{SVG}circle[@r='4']")
    }
    contacts = svg.findall(f"{SVG}path[@class='closed-contact']")
    if name == "wiring-esp32-cyberbrick-core":
        assert len(contacts) == 1 and "normally closed" in visible_text(svg)
    else:
        assert len(contacts) == 2 and "closed at rest" in visible_text(svg)
    for contact in contacts:
        path = re.fullmatch(r"M(\d+) (\d+) v(-\d+) h(\d+) v(\d+)", contact.attrib["d"])
        assert path is not None
        x, y, dy0, dx, dy1 = map(int, path.groups())
        assert dy0 + dy1 == 0
        assert (x, y) in terminals and (x + dx, y) in terminals


@pytest.mark.parametrize("sample", ("room-sensor", "tcp-route", "c3-button-led"))
def test_usb_supply_direction_is_separate_from_data(sample: str) -> None:
    name = f"wiring-esp32-{sample}"
    svg = root(name, "dark")
    words = visible_text(svg)
    assert "USB data both ways" in words
    usb = next(p for p in pins(name) if p["pin"] == "USB")
    assert f"{usb['voltage']} from host" in words
    if sample in ("room-sensor", "tcp-route"):
        assert "board GND" in words
    data, power = svg.findall(f"{SVG}path[@marker-end]")
    assert data.get("marker-start") and not power.get("marker-start")
    start, end = power.attrib["d"][1:].split(" L")
    assert int(start.split()[0]) > int(end.split()[0])


def test_local_feedback_and_separate_witness_have_different_paths() -> None:
    loop = visible_text(root("wiring-pico-light-loop", "dark"))
    assert "GP26" in loop and "Local feedback" in loop
    assert "Independent optical witness" in loop and "no data route to the agent" in loop
    for sample in ("keypad-status-board", "oled-notice"):
        svg = root(f"wiring-pico-{sample}", "light")
        assert sum(t.text == "enable" for t in svg.iter(f"{SVG}text")) == 2
    assert "SPI isolator" in visible_text(root("wiring-pico-keypad-status-board", "light"))


def test_scripted_examples_name_the_evidence_that_crosses_the_boundary() -> None:
    camera = visible_text(root("pipeline-jetson-camera-check", "dark"))
    assert "Synthetic frames" in camera and "Simulated detector" in camera
    assert "Local model (GPU)" not in camera
    assert "Separate tray camera only" in visible_text(root("edge-model-pipeline", "light"))
    still = root("pipeline-jetson-detect-objects", "light")
    assert "unknown (blind)" in visible_text(still)
    boundary = still.find(f"{SVG}rect[@stroke-dasharray]")
    assert boundary is not None
    right = float(boundary.attrib["x"]) + float(boundary.attrib["width"])
    labels = {t.text: float(t.attrib["x"]) for t in still.iter(f"{SVG}text")}
    assert labels["Unusable crop? Report blind."] < right < labels["Blind status only"]
    report = root("pipeline-jetson-summarise-facts", "light")
    summary = visible_text(report)
    facts = json.loads((EXAMPLES / "jetson/summarise-facts/scenario.json").read_text())["facts"]
    assert all(summary.count(fact["ref"]) >= 2 for fact in facts)
    labels = {t.text: float(t.attrib["y"]) for t in report.iter(f"{SVG}text")}
    assert labels["summary"] < labels["+ sources"]


@pytest.mark.parametrize("name", sorted(PIPELINES))
def test_a_pipeline_figure_names_its_model_licence_and_fact_kind(name: str) -> None:
    folder = EXAMPLES / "jetson" / PIPELINES[name]
    model = cast(dict[str, str], json.loads((folder / "model.json").read_text()))
    words = visible_text(root(name, "light")).replace("/ ", "/")
    assert model["id"] in words
    assert model["licence"] in words and model["provenance"] in words
    assert "kind: inferred" in words and "Never leaves the worker" in words
    assert "No timing" in words


def test_safety_four_places_each_item() -> None:
    words = visible_text(root("safety-four", "light"))
    for item in ("Local stop", "Safe state", "Device limit", "Local approval"):
        assert item in words
    assert "safeguard" in words and "Each card sits under" not in words
    assert "Button wired to Pico GP10" in words and "reset press does not count" in words
    assert FIRMWARE_FREE in words
    assert "Pico firmware" in words and "console" in words


def test_figure_pages_that_exist_today_resolve() -> None:
    """Sample READMEs are named relative to docs/; they exist now, unlike planned tutorials."""
    for e in entries():
        for page in cast(list[str], e["pages"]):
            if page.startswith("../examples/"):
                assert (SRC / "docs" / page).resolve().is_file(), page


def test_the_wiring_generator_refuses_a_schematic_that_disagrees_with_the_json() -> None:
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from wiring import Sample, Row, El, PICO; import wiring;"
        "s = Sample('pico/led-pulse-with-stop', PICO, 'T', 't.md',"
        " rows=(Row('GP99', 'sense', ()),"
        " Row('GP15', 'load', (El('R', 300, match=('relay',)), El('GND', 360)))));"
        "print('\\n'.join(wiring.draw(s).problems()))"
    )
    run = subprocess.run(
        [sys.executable, "-c", script, str(BUILD.parent)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "are not the pins of wiring.json in order" in run.stdout
    assert "row for a pin not in wiring.json: GP99" in run.stdout
    assert 'GP15: "relay" is not in its connects_to' in run.stdout
    assert "the series contact lacks the firmware-free words" in run.stdout


def test_every_board_and_jetson_sample_has_a_figure() -> None:
    assert {EXAMPLES / folder / "wiring.json" for folder in WIRING.values()} == set(
        EXAMPLES.glob("*/*/wiring.json")
    )
    assert {EXAMPLES / "jetson" / folder / "model.json" for folder in PIPELINES.values()} == set(
        EXAMPLES.glob("jetson/*/model.json")
    )
    loop = visible_text(root("wiring-pico-light-loop", "light"))
    assert "witness uses its own powered board" in loop and "clear the boot latch" in loop
    assert "press for a pulse" not in loop


def test_preview_keeps_themes_and_marker_ids_in_separate_documents(tmp_path: Path) -> None:
    path = tmp_path / "review.html"
    subprocess.run([sys.executable, str(BUILD), "--preview", str(path)], check=True)
    images = re.findall(r'src="data:image/svg\+xml,([^"]+)"', path.read_text())
    assert [unquote(image) for image in images] == [
        (FIGURES / f"{name}-{theme}.svg").read_text() for name in NAMES for theme in THEMES
    ]


@pytest.mark.skipif(shutil.which("inkscape") is None, reason="optional Inkscape CLI not installed")
def test_inkscape_rendered_labels_fit_in_both_themes() -> None:
    result = subprocess.run(
        [sys.executable, str(BUILD), "--check", "--measure"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_the_kit_rejects_line_collisions_escaped_labels_and_poor_contrast() -> None:
    script = """
from kit import Fig
f = Fig("example", "Layout", "Intentionally malformed figure", height=100)
box = f.box(10, 12, 80, 44, "sense", [])
f.text(30, 30, "Overlong manual label", owner=box)
f.text(200, 75, "Collision", fg="bg")
f.line(208, 10, 208, 96, dash=True)
f.zone(400, 10, 200, 80)
f.text(380, 35, "Boundary")
print(*f.problems(), sep=chr(10))
"""
    run = subprocess.run(
        [sys.executable, "-c", script], cwd=BUILD.parent, capture_output=True, text=True, check=True
    )
    assert "escapes the inset" in run.stdout and 'crosses text "Collision"' in run.stdout
    assert 'crosses text "Boundary"' in run.stdout
    for theme in THEMES:
        assert f"{theme}: text contrast below 4.5:1" in run.stdout
