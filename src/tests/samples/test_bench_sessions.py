"""Check the owner's bench cards without opening a hardware port."""

import json
import os
import re
import select
import shlex
import subprocess
import tomllib
import tty
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from examples.esp32.simulation import Device
from examples.pico.lab import PULLED_OPEN_MAX, Lab
from firmware.esp32.boards import CONTACT_PIN
from firmware.pico.boards import LAMP_PIN, SOIL_PIN
from firmware.pico.deploy import build_bundle
from firmware.pico.keypad import KEYPAD_BUTTONS

SRC = Path(__file__).resolve().parents[2]
BENCH = SRC / "examples/bench-sessions"
SNIPPETS = BENCH / "snippets"
INCLUDE = re.compile(r"<!-- include: (\S+) -->\n```\w+\n(.*?)^```$", re.M | re.S)
LINK = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
CLI = re.compile(r"\buv run neuromast ([^\n]+)")
FLAGS = re.compile(r"(?<![\w-])--[a-z][\w-]*")


@dataclass(frozen=True)
class Card:
    page: str
    family: str
    sample: str
    profile: str
    test: str
    facts: tuple[str, ...]

    @property
    def sample_path(self) -> Path:
        return SRC / "examples" / self.family / self.sample

    def snippet(self, step: str) -> Path:
        return SNIPPETS / f"{step}-{self.profile}.sh"


CARDS = (
    Card(
        "01-pico-enviro-read.md",
        "pico",
        "enviro-monitor",
        "enviro-plus",
        "test_enviro_monitor",
        ("temperature", "humidity", "pressure", "gas_resistance", "illuminance", "button"),
    ),
    Card(
        "02-esp32-room-sensor.md",
        "esp32",
        "room-sensor",
        "room-sensor",
        "test_esp32_discovery_and_reads[room-sensor-refs1]",
        ("temperature", "contact"),
    ),
    Card(
        "03-pico-soil-unplug.md",
        "pico",
        "soil-watch",
        "picobricks-read-reduced",
        "test_soil_watch",
        ("soil_raw", "button"),
    ),
    Card(
        "04-pico-led-pulse-with-stop.md",
        "pico",
        "led-pulse-with-stop",
        "bench-led",
        "test_led_pulse_with_stop",
        ("button",),
    ),
    Card(
        "05-esp32-c3-button-led.md",
        "esp32",
        "c3-button-led",
        "c3-button-led",
        "test_esp32_discovery_and_reads[c3-button-led-refs0]",
        ("button",),
    ),
)


def run(
    args: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args, cwd=SRC, env=env, capture_output=True, text=True, check=False, timeout=40
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


@pytest.mark.parametrize("page", sorted(BENCH.glob("*.md")), ids=lambda page: page.name)
def test_bench_relative_links(page: Path) -> None:
    prose = re.sub(r"^```.*?^```$", "", page.read_text(), flags=re.M | re.S)
    for link in LINK.findall(prose):
        if link.startswith("https://"):
            continue
        path, _, anchor = link.partition("#")
        target = page.parent / path if path else page
        assert target.is_file(), link
        if anchor:
            headings = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
            assert anchor in {
                re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-") for heading in headings
            }, link


@pytest.mark.parametrize("card", CARDS, ids=lambda card: card.profile)
def test_bench_card_sources_and_cli_options(card: Card) -> None:
    text = (BENCH / card.page).read_text()
    includes = {SRC / path: contents for path, contents in INCLUDE.findall(text)}
    assert all(path.read_text() == contents for path, contents in includes.items())

    sample = tomllib.loads((card.sample_path / "sample.toml").read_text())
    assert sample["name"] == card.sample
    assert sample["run"] in text
    assert (
        includes[card.sample_path / sample["output"]]
        == (card.sample_path / "output.txt").read_text()
    )
    assert all(card.snippet(step) in includes for step in ("build", "pair", "e2e"))
    for row in json.loads((card.sample_path / "wiring.json").read_text())["pins"]:
        assert re.search(rf"^\| {re.escape(row['pin'])} \| .* \| Check on the board \|", text, re.M)

    cli_calls = CLI.findall(text.replace("\\\n", " "))
    assert cli_calls, "show the real gateway invocation"
    for args in cli_calls:
        words = shlex.split(args.strip("` "))
        first_option = next(
            (index for index, word in enumerate(words) if word.startswith("--")), len(words)
        )
        commands = words[:first_option]
        help_text = run(["uv", "run", "neuromast", *commands, "--help"]).stdout
        assert set(FLAGS.findall(args)) <= set(FLAGS.findall(help_text)), args

    # Collect the exact test node selector without enabling a board fixture.
    e2e = shlex.split(card.snippet("e2e").read_text().replace("\\\n", " "))
    assert e2e[-1] == f"e2e/test_{card.family}_samples.py::{card.test}"
    command = e2e[e2e.index("uv") :]
    assert card.test in run([*command, "--collect-only"]).stdout


def environment(home: Path, port: str) -> dict[str, str]:
    passthrough = {
        key: os.environ[key]
        for key in ("HOME", "PATH", "TMPDIR", "UV_PYTHON", "UV_PROJECT_ENVIRONMENT")
        if key in os.environ
    }
    return passthrough | {
        "BENCH_HOME": str(home),
        "BENCH_PORT": port,
        "SOIL_ADC_GPIO": "28",  # Scripted.
        "SOIL_OPEN_MAX": "128",  # Scripted.
    }


def build(card: Card, home: Path, port: str) -> dict[str, Any]:
    home.mkdir(mode=0o700)
    output = run(["sh", str(card.snippet("build"))], env=environment(home, port)).stdout
    expected_path = (
        card.sample_path / "flash.txt" if card.family == "pico" else SNIPPETS / "mpremote-esp32.txt"
    )
    printed = (home / "install.sh").read_text()
    bundle = str((home / "bundle").resolve())
    normalized = "".join(
        shlex.join(
            f"/dev/verified-{card.family}"
            if arg == port
            else arg.replace(bundle, f"/tmp/example-{card.family}/bundle", 1)
            for arg in shlex.split(line)
        )
        + "\n"
        for line in printed.splitlines()
    )
    assert normalized == expected_path.read_text()
    assert printed in output
    filename = f"{card.family}-build.json"
    metadata: dict[str, Any] = json.loads((home / "bundle" / filename).read_text())
    assert metadata["board"] == card.profile
    assert metadata == json.loads((home / "rebuilt" / filename).read_text())
    assert metadata["fw"] in output
    return metadata


@pytest.mark.parametrize("card", CARDS, ids=lambda card: card.profile)
def test_bench_bundle_and_reviewed_install_commands(card: Card, tmp_path: Path) -> None:
    port = "/dev/scripted port"
    home = tmp_path / "bench space"
    build(card, home, port)

    # Execute the card's install wrapper against a stand-in, never against mpremote or a board.
    fake = tmp_path / "uvx"
    fake.write_text('#!/bin/sh\nprintf "%s\\0" "$@"\n')
    fake.chmod(0o700)
    env = environment(home, port) | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    executed = run(["sh", str(SNIPPETS / "install.sh")], env=env).stdout.split("\0")[:-1]
    expected = [
        arg for line in (home / "install.sh").read_text().splitlines() for arg in shlex.split(line)
    ]
    assert executed == expected


@contextmanager
def simulated_serial(device: Lab | Device) -> Generator[str]:
    """Expose the firmware stand-in as a tty, with no access to physical serial ports."""
    master, slave = os.openpty()
    stop = Event()

    def relay() -> None:
        while not stop.is_set():
            if select.select([master], [], [], 0.05)[0]:
                device.write(os.read(master, 4096))
                reply = device.read()
                while reply:
                    reply = reply[os.write(master, reply) :]

    try:
        tty.setraw(slave)
        with ThreadPoolExecutor(max_workers=1) as executor:
            worker = executor.submit(relay)
            try:
                yield os.ttyname(slave)
            finally:
                stop.set()
            worker.result(timeout=2)
    finally:
        os.close(master)
        os.close(slave)


def read_snapshot(env: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    output = run(["sh", str(SNIPPETS / "read.sh")], env=env).stdout
    result = json.loads(output)
    assert result["evidence"] == "simulated"
    assert result["description"]["scopes"] == ["observe"]
    assert result["description"]["thing"]["actions"] == {}
    assert result["description"]["thing_state"]["health"] == "ok"
    return result["description"], {fact["fact"]: fact for fact in result["snapshot"]["facts"]}


@pytest.mark.parametrize("card", CARDS, ids=lambda card: card.profile)
def test_bench_pair_live_route_and_board_e2e_on_pty(card: Card, tmp_path: Path) -> None:
    # Build once to get firmware identity for the stand-in. Rebuild with its actual PTY below.
    fixture = tmp_path / "fixture"
    metadata = build(card, fixture, "/dev/scripted")
    if card.family == "pico":
        device = Lab(card.profile, fixture)
        device.port.node.fw = metadata["fw"]
        device.port.node.open_window()
    else:
        manifest = (fixture / "bundle" / "manifest.json").read_bytes()
        device = Device(card.profile, manifest, metadata["fw"])
        device.press()
    home = tmp_path / "bench"
    with simulated_serial(device) as port:
        assert build(card, home, port) == metadata
        env = environment(home, port)
        pair = card.snippet("pair").read_text()
        paired = run(["sh", "-c", pair.rstrip() + " --simulated\n"], env=env)
        assert paired.stdout.startswith("simulated paired urn:nm:thing:")
        assert (home / "link.hex").stat().st_mode & 0o077 == 0

        description, facts = read_snapshot(env)
        assert set(facts) == set(card.facts)
        assert description["thing"]["nm:site"]["fw"] == metadata["fw"]
        for fact in facts.values():
            assert fact["simulated"] and fact["kind"] == "measured" and fact["state"] == "fresh"
        if card.profile in ("bench-led", "c3-button-led"):
            assert description["thing_state"]["latched"] == ["actuation"]
            assert facts["button"]["value"] is False

        e2e = run(["sh", str(card.snippet("e2e"))], env=env)
        assert "1 passed" in e2e.stdout

        if card.profile in ("bench-led", "c3-button-led"):
            device.press()
            output = run(["sh", str(SNIPPETS / "device-limit.sh")], env=env).stdout
            preview = json.loads(output)
            assert preview["evidence"] == "simulated"
            assert preview["refused"]["enforcer"] == "device"
            assert preview["refused"]["bound"] == 500
            if isinstance(device, Lab):
                assert device.machine.Pin[LAMP_PIN].rises == 0
            else:
                assert not device.lit

        if card.profile == "room-sensor":
            assert isinstance(device, Device)
            assert facts["contact"]["value"] == "open"
            switch = device.machine.Pin.pins[CONTACT_PIN]
            switch.value(0)
            assert read_snapshot(env)[1]["contact"]["value"] == "closed"
            switch.value(1)
            assert read_snapshot(env)[1]["contact"]["value"] == "open"

        if card.profile == "picobricks-read-reduced":
            assert isinstance(device, Lab)
            device.machine.adcs[SOIL_PIN].raw = 0
            device.advance(2000)
            _, unplugged = read_snapshot(env)
            soil = unplugged["soil_raw"]
            assert (soil["state"], soil["why"], soil["value"]) == ("unknown", "open_circuit", None)
            assert soil["last_valid"]["value"] == facts["soil_raw"]["value"]
            device.machine.adcs[SOIL_PIN].raw = 20_000
            device.advance(2000)
            _, recovered = read_snapshot(env)
            assert recovered["soil_raw"]["state"] == "fresh"
            assert recovered["soil_raw"]["value"] == 20_000


def test_keypad_bench_pair_and_reads_over_pty(tmp_path: Path) -> None:
    profile = "keypad-status-board"
    node = Lab(profile, tmp_path)
    bundle = tmp_path / "bundle"
    build_bundle(bundle, profile)
    metadata = json.loads((bundle / "pico-build.json").read_text())
    node.port.node.fw = metadata["fw"]
    node.press()

    home = tmp_path / "bench"
    home.mkdir(mode=0o700)
    with simulated_serial(node) as port:
        pair = run(
            [
                "uv",
                "run",
                "python",
                "examples/bench-sessions/bench_route.py",
                "pair",
                str(home),
                profile,
                str(bundle),
                port,
                "--simulated",
            ]
        )
        assert pair.stdout.startswith("simulated paired urn:nm:thing:")
        env = environment(home, port)
        description, facts = read_snapshot(env)
        assert set(facts) == set(KEYPAD_BUTTONS)
        assert all(fact["state"] == "fresh" and fact["value"] is False for fact in facts.values())
        assert description["thing_state"]["latched"] == ["actuation"]
        result = run(
            [
                "uv",
                "run",
                "pytest",
                "-q",
                "--board",
                "pico",
                "e2e/test_pico_samples.py::test_keypad_status_board",
            ],
            env=env
            | {
                "NEUROMAST_E2E_PICO": port,
                "PICO_LINK_KEY_FILE": str(home / "link.hex"),
            },
        )
        assert "1 passed" in result.stdout
    assert node.keypad is not None and not node.keypad.lights.frames


SENSORS = "picobricks-read-sensors"
SENSOR_FACTS = {
    "soil_raw": 24_718,
    "temperature": 22.1,
    "humidity": 46.0,
    "light_raw": 4_000,
    "pot_raw": 320,
    "button": False,
}


def sensor_environment(home: Path, port: str) -> dict[str, str]:
    """The read-sensors card's answers: GP28 with the internal pull-down (scripted)."""
    return environment(home, port) | {
        "SOIL_OPEN_MAX": str(PULLED_OPEN_MAX),
        "SOIL_PULL_DOWN": "1",
    }


def test_read_sensors_bench_card_shows_its_exact_snippets() -> None:
    text = (BENCH / "06-pico-read-sensors.md").read_text()
    includes = {SRC / path: contents for path, contents in INCLUDE.findall(text)}
    assert all(path.read_text() == contents for path, contents in includes.items())
    for step in ("build", "pair", "e2e"):
        assert SNIPPETS / f"{step}-{SENSORS}.sh" in includes
    assert SNIPPETS / "check-shtc3.sh" in includes
    # The card's own I2C check names only the SHTC3 and never scans the bus.
    check = (SNIPPETS / "check-shtc3.sh").read_text()
    addresses = re.findall(r"(?:writeto|readfrom)\((0x[0-9a-f]+)", check)
    assert set(addresses) == {"0x70"} and "scan" not in check


def test_read_sensors_bench_pair_observe_and_e2e_on_pty(tmp_path: Path) -> None:
    """Rehearse the W3 read profile: build, pair, observe, e2e, then a CRC fault and a NACK."""
    build_sensors = ["sh", str(SNIPPETS / f"build-{SENSORS}.sh")]
    fixture = tmp_path / "fixture"
    fixture.mkdir(mode=0o700)
    run(build_sensors, env=sensor_environment(fixture, "/dev/scripted"))
    metadata = json.loads((fixture / "bundle" / "pico-build.json").read_text())
    assert (metadata["board"], metadata["soil_pin"], metadata["soil_open_max"]) == (
        SENSORS,
        28,
        PULLED_OPEN_MAX,
    )
    assert metadata["soil_pull_down"] is True
    device = Lab(SENSORS, fixture)
    machine = device.sensors
    assert machine is not None
    device.port.node.fw = metadata["fw"]
    device.port.node.open_window()
    home = tmp_path / "bench"
    home.mkdir(mode=0o700)
    with simulated_serial(device) as port:
        env = sensor_environment(home, port)
        output = run(build_sensors, env=env).stdout
        assert json.loads((home / "bundle" / "pico-build.json").read_text()) == metadata
        assert metadata["fw"] in output
        pair = (SNIPPETS / f"pair-{SENSORS}.sh").read_text()
        paired = run(["sh", "-c", pair.rstrip() + " --simulated\n"], env=env)
        assert paired.stdout.startswith("simulated paired urn:nm:thing:")

        description, facts = read_snapshot(env)
        assert description["thing"]["nm:site"]["fw"] == metadata["fw"]
        assert {name: fact["value"] for name, fact in facts.items()} == SENSOR_FACTS
        for fact in facts.values():
            assert fact["simulated"] and fact["kind"] == "measured" and fact["state"] == "fresh"
        units = {
            name: prop.get("unit") for name, prop in description["thing"]["properties"].items()
        }
        assert (units["temperature"], units["humidity"]) == ("Cel", "%RH")

        e2e = run(["sh", str(SNIPPETS / f"e2e-{SENSORS}.sh")], env=env)
        assert "1 passed" in e2e.stdout

        # A CRC failure on one word leaves that fact unknown with its last good value.
        machine.sensor.corrupt = {"temperature"}
        device.advance(2000)
        _, crc = read_snapshot(env)
        temperature = crc["temperature"]
        assert (temperature["state"], temperature["why"], temperature["value"]) == (
            "unknown",
            "fault",
            None,
        )
        assert temperature["last_valid"]["value"] == 22.1
        assert crc["humidity"]["state"] == "fresh"

        # A NACK loses both words; the soil probe can go open at the same time. The pull-down
        # holds the open socket below the ceiling instead of letting it float into a count.
        machine.sensor.corrupt = set()
        machine.sensor.nack = True
        machine.adcs[SOIL_PIN].open = True
        device.advance(2000)
        _, lost = read_snapshot(env)
        for name, why in (
            ("temperature", "no_response"),
            ("humidity", "no_response"),
            ("soil_raw", "open_circuit"),
        ):
            assert (lost[name]["state"], lost[name]["why"]) == ("unknown", why)
        assert lost["humidity"]["last_valid"]["value"] == 46.0
        assert lost["soil_raw"]["last_valid"]["value"] == 24_718
        assert lost["pot_raw"]["state"] == "fresh"

        machine.sensor.nack = False
        machine.adcs[SOIL_PIN].open = False
        machine.adcs[SOIL_PIN].raw = 20_000
        device.advance(2000)
        _, recovered = read_snapshot(env)
        assert all(fact["state"] == "fresh" for fact in recovered.values())
        assert recovered["soil_raw"]["value"] == 20_000
    assert set(machine.bus.addresses) == {0x70}
    assert not machine.Pin.outputs and not machine.Timer.created


WIRING_PAGES = (
    BENCH / "03-pico-soil-unplug.md",
    BENCH / "06-pico-read-sensors.md",
    SRC / "docs/recipes/soil-unplug.md",
    SRC / "docs/recipes/parts-to-paired-device.md",
)


@pytest.mark.parametrize("page", WIRING_PAGES, ids=lambda page: page.name)
def test_the_wiring_check_comes_after_the_soil_reads_and_before_the_threshold(
    page: Path,
) -> None:
    text = page.read_text()
    includes = [SRC / path for path, _ in INCLUDE.findall(text)]
    order = [
        includes.index(SNIPPETS / name)
        for name in ("soil-preflight.sh", "wiring-check.sh", "wiring-check.txt", "soil-ceiling.sh")
    ]
    assert order == sorted(order)
    assert all((SRC / path).read_text() == contents for path, contents in INCLUDE.findall(text))


def test_the_wiring_check_snippet_runs_the_printed_commands_and_its_transcript_is_real_output(
    tmp_path: Path,
) -> None:
    from firmware.pico.wiring_check import check
    from tests.firmware.fakes import Machine

    port = "/dev/scripted port"
    home = tmp_path / "bench space"
    home.mkdir(mode=0o700)
    fake = tmp_path / "uvx"
    fake.write_text('#!/bin/sh\nprintf "%s\\0" "$@"\n')
    fake.chmod(0o700)
    env = environment(home, port) | {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    output = run(["sh", str(SNIPPETS / "wiring-check.sh")], env=env).stdout
    printed = (home / "wiring.sh").read_text()
    lines = [shlex.split(line) for line in printed.splitlines()]
    executed = output[len(printed) :].split("\0")[:-1]
    assert output.startswith(printed)
    assert executed == [arg for line in lines for arg in line]
    script = (home / "wiring" / "wiring_check_gp28.py").resolve()
    assert lines == [
        ["mpremote", "connect", port, "run", str(script)],
        ["mpremote", "connect", port, "soft-reset"],
    ]

    transcript = (SNIPPETS / "wiring-check.txt").read_text().splitlines()
    example = "/tmp/example-pico/wiring/wiring_check_gp28.py"
    assert transcript[:2] == [
        f"mpremote connect /dev/verified-pico run {example}",
        "mpremote connect /dev/verified-pico soft-reset",
    ]
    machine = Machine()
    machine.ADC(28).open = True  # The owner's open socket: medians 288 and 65,535 (real).
    assert transcript[2:] == check(machine, lambda _: None, 28)


PORTABLE = sorted([*BENCH.glob("*.md"), *SNIPPETS.iterdir(), *(SRC / "docs/recipes").rglob("*.md")])


@pytest.mark.parametrize("path", PORTABLE, ids=lambda path: path.name)
def test_owner_commands_never_chain_mpremote_or_need_gnu_timeout(path: Path) -> None:
    """Chaining `mount ... + soft-reset` raised NameError, and macOS has no `timeout` (27 Nov)."""
    text = path.read_text()
    assert not re.search(r"\bmpremote\b[^\n]* \+ ", text), "run each mpremote command on its own"
    assert not re.search(r"(?:^|[\s;(&|`$])g?timeout\s+-?\d", text, re.M), "macOS has no timeout"
