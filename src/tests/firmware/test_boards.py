"""Exercise both Pico hardware profiles through the gateway frame codec."""

import ast
import json
import sys
from pathlib import Path

import pytest

from firmware.pico import deploy
from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    DHT_PERIOD_MS,
    LAMP_PIN,
    LIGHT_PIN,
    OLED_ADDRESS,
    POT_PIN,
    RELAY_PIN,
    SHTC3_ADDRESS,
    SHTC3_MEASURE_MS,
    SHTC3_PERIOD_MS,
    SHTC3_WAKE_MS,
    SOIL_PIN,
    STOP_SENSE_PIN,
    EnviroPlus,
    PicoBricks,
    PicoBricksRead,
    PicoBricksSensors,
    shtc3_crc,
)
from firmware.pico.deploy import build_bundle, manifest_for
from firmware.pico.limits import ACTUATION, LAMP_MAX_ON_MS, LAMP_ON_MS_PER_MIN, RELAY_WINDOW_MS
from firmware.pico.main import BUTTON_DEBOUNCE_MS, WIPE_MS
from firmware.pico.status import StatusDisplay
from neuromast.sim.port import Clock, Memory
from tests.firmware.fakes import (
    DHT,
    FRAMEBUF,
    Machine,
    PicoPort,
    Pins,
    SensorMachine,
    SHTC3Sensor,
    dht_module,
    module,
    pico_port,
    shtc3_word,
)
from tests.support import SECRET, THING, Gateway


def test_picobricks_reports_live_readings_and_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    dht = DHT()
    monkeypatch.setitem(sys.modules, "dht", dht_module(dht))
    machine = Machine()
    clock = Clock()
    board = PicoBricks(machine, clock, False)
    port = pico_port(board, clock, manifest_for("picobricks", False), acting=True)
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    machine.adcs[SOIL_PIN].raw = 24_718
    machine.adcs[LIGHT_PIN].raw = 10_233
    refs = ["soil_raw", "light_raw", "temperature", "humidity", "button"]
    result = gateway.call("read", {"refs": refs})
    assert result["pack"] == [
        {"n": "soil_raw", "v": 24_718},
        {"n": "light_raw", "v": 10_233},
        {"n": "temperature", "v": 22},
        {"n": "humidity", "v": 57},
        {"n": "button", "vb": False},
    ]
    assert dht.measures == 1
    clock.ms += DHT_PERIOD_MS
    machine.adcs[SOIL_PIN].raw = 0
    dht.connected = False
    result = gateway.call("read", {"refs": ["soil_raw", "temperature", "humidity"]})
    assert result["pack"] == []
    assert result["unknown"] == [
        {"n": "soil_raw", "why": "open_circuit"},
        {"n": "temperature", "why": "no_response"},
        {"n": "humidity", "why": "no_response"},
    ]
    machine.adcs[SOIL_PIN].raw = 24_718
    assert gateway.call("read", {"refs": ["soil_raw"]})["pack"] == [{"n": "soil_raw", "v": 24_718}]


def test_button_pairs_wipes_and_requires_a_fresh_press(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    machine = Machine()
    clock = Clock()
    board = PicoBricks(machine, clock, False)
    port = pico_port(board, clock, manifest_for("picobricks", False), acting=True)
    gateway = Gateway(port)
    pair = {"v": "nm05", "thing": THING, "s": SECRET.hex()}
    assert gateway.ask(None, 0, "pair", pair)["error"]["data"]["field"] == "window"
    button = machine.Pin[BRICKS_BUTTON_PIN]
    button.value(1)
    port.read()
    clock.ms += BUTTON_DEBOUNCE_MS
    port.read()
    assert gateway.ask(None, 0, "pair", pair)["result"]["thing"] == THING
    port.reboot()
    assert port.node.s == SECRET.hex()
    clock.ms = WIPE_MS
    port.read()
    assert port.node.s is None
    assert gateway.ask(None, 0, "pair", pair)["error"]["data"]["field"] == "window"
    button.value(0)
    port.read()
    clock.ms += BUTTON_DEBOUNCE_MS
    port.read()
    button.value(1)
    port.read()
    clock.ms += BUTTON_DEBOUNCE_MS
    port.read()
    assert gateway.ask(None, 0, "pair", pair)["result"]["thing"] == THING


def test_pulse_budget_and_maximum_on_time_are_enforced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    machine = Machine()
    clock = Clock()
    board = PicoBricks(machine, clock, False)
    machine.Pin[STOP_SENSE_PIN].value(1)
    port = pico_port(board, clock, manifest_for("picobricks", False), acting=True)
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    lamp = machine.Pin[LAMP_PIN]
    assert gateway.admit("relay", "disabled")["reason"] == "unsupported"
    refusal = gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS + 1}, "too-long")
    assert (refusal["reason"], refusal["bound"]) == ("out_of_range", LAMP_MAX_ON_MS)
    assert lamp.rises == 0
    for index in range(LAMP_ON_MS_PER_MIN // LAMP_MAX_ON_MS):
        reply = gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS}, f"pulse-{index}")
        assert lamp() and reply["until"] == clock.ms + LAMP_MAX_ON_MS
        timer = machine.Timer.created[0]
        assert timer.period_ms == LAMP_MAX_ON_MS
        clock.ms = reply["until"]
        timer.fire()
        assert not lamp()
        gateway.poll()
        assert not lamp()
    assert lamp.rises == LAMP_ON_MS_PER_MIN // LAMP_MAX_ON_MS
    assert gateway.write("lamp", {"for_ms": 1}, "budget-empty")["reason"] == "over_budget"


def test_board_clock_expires_relay_without_gateway_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    machine = Machine()
    clock = Clock()
    board = PicoBricks(machine, clock, True)
    machine.Pin[STOP_SENSE_PIN].value(1)
    port = pico_port(board, clock, manifest_for("picobricks", True), acting=True)
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    reply = gateway.write("relay", {"on": True}, "hold")
    relay = machine.Pin[RELAY_PIN]
    assert reply["lease_end"] == clock.ms + RELAY_WINDOW_MS and relay()
    clock.ms += RELAY_WINDOW_MS - 1
    gateway.poll()
    assert relay()
    renewed = gateway.renew("relay", "hold", RELAY_WINDOW_MS)
    timer = machine.Timer.created[1]
    assert timer.period_ms == RELAY_WINDOW_MS
    clock.ms = renewed["lease_end"]
    timer.fire()
    assert not relay()
    gateway.poll()
    assert not relay()
    assert gateway.events[-1]["why"] == "lease_expired"


def test_series_stop_latches_until_local_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "dht", dht_module(DHT()))
    machine = Machine()
    clock = Clock()
    board = PicoBricks(machine, clock, True)
    contact = machine.Pin[STOP_SENSE_PIN]
    contact.value(1)
    port = pico_port(board, clock, manifest_for("picobricks", True), acting=True)
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    gateway.write("lamp", {"for_ms": LAMP_MAX_ON_MS}, "pulse")
    gateway.write("relay", {"on": True}, "hold")
    lamp, relay = machine.Pin[LAMP_PIN], machine.Pin[RELAY_PIN]
    assert lamp() and relay()
    contact.value(0)
    assert not lamp() and not relay()
    contact.value(1)
    gateway.poll()
    assert not lamp() and not relay()
    assert gateway.events[-1]["kind"] == "stop" and gateway.events[-1]["latched"]
    assert gateway.admit("lamp", "next")["reason"] == "stop_latched"
    port.reboot()
    assert port.node.latched == [ACTUATION]
    assert not lamp() and not relay()
    clock.ms = 100_000
    gateway.hello()
    machine.Pin[BRICKS_BUTTON_PIN].value(1)
    gateway.poll()
    clock.ms += BUTTON_DEBOUNCE_MS
    gateway.poll()
    assert gateway.call("health", {})["latched"] == []
    assert not lamp() and not relay()
    assert gateway.write("lamp", {"for_ms": 50}, "after-reset")["state"] == "running"


def test_enviro_reports_pimoroni_values_and_has_no_outputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BME:
        def __init__(self) -> None:
            self.status = 0xB0
            self.samples = 0

        def read(self) -> tuple[float, float, float, float, int, int, int]:
            self.samples += 1
            return 21.5, 101_300.0, 56.0, 16_000.0, self.status, 0, 0

    class LTR:
        LUX = 6
        ready = True

        def get_reading(self) -> tuple[float, ...] | None:
            return (0, 0, 0, 0, 0, 0, 123.25) if self.ready else None

    bme, ltr = BME(), LTR()
    bus = object()

    def i2c(*, sda: int, scl: int) -> object:
        assert (sda, scl) == (4, 5)
        return bus

    def open_bme(i2c_bus: object, *, address: int) -> BME:
        assert i2c_bus is bus and address == 0x77
        return bme

    def open_ltr(i2c_bus: object) -> LTR:
        assert i2c_bus is bus
        return ltr

    for name, fake in {
        "pimoroni_i2c": module("pimoroni_i2c", PimoroniI2C=i2c),
        "breakout_bme68x": module("breakout_bme68x", BreakoutBME68X=open_bme),
        "breakout_ltr559": module("breakout_ltr559", BreakoutLTR559=open_ltr),
    }.items():
        monkeypatch.setitem(sys.modules, name, fake)
    machine = Machine()
    clock = Clock()
    board = EnviroPlus(machine, clock)
    port = pico_port(board, clock, manifest_for("enviro-plus", False), acting=False)
    gateway = Gateway(port)
    gateway.pair()
    gateway.hello()
    refs = ["temperature", "pressure", "humidity", "gas_resistance", "illuminance"]
    result = gateway.call("read", {"refs": refs})
    assert result["pack"] == [
        {"n": name, "v": value}
        for name, value in zip(refs, [21.5, 101_300.0, 56.0, 16_000.0, 123.25], strict=True)
    ]
    assert bme.samples == 1
    clock.ms += 2_000
    bme.status = 0x80
    ltr.ready = False
    result = gateway.call("read", {"refs": refs})
    assert result["unknown"] == [
        {"n": "gas_resistance", "why": "warming_up"},
        {"n": "illuminance", "why": "warming_up"},
    ]
    assert gateway.admit("relay", "cannot-act")["reason"] == "unsupported"
    assert not machine.Pin.outputs


SENSOR_REFS = ["soil_raw", "temperature", "humidity", "light_raw", "pot_raw", "button"]
OPEN_MAX = 4_500  # Scripted.


class SensorRig:
    """The read-sensors profile on a scripted later carrier, paired over the gateway codec."""

    def __init__(self, *, panel: bool = False) -> None:
        self.clock = Clock()
        self.machine = SensorMachine(self.clock, panel=panel)
        self.waits: list[int] = []
        self.board = PicoBricksSensors(
            self.machine, self.clock, self.waits.append, soil_open_max=OPEN_MAX
        )
        self.status = StatusDisplay(self.machine, self.clock) if panel else None
        self.port = PicoPort(
            self.clock,
            Memory(),
            bytes,
            board=self.board,
            manifest=manifest_for("picobricks-read-sensors"),
            status=self.status,
            observed=self.board,
        )
        self.gateway = Gateway(self.port, at=0)
        self.sensor: SHTC3Sensor = self.machine.sensor
        self.machine.adcs[SOIL_PIN].raw = 24_718
        self.machine.adcs[LIGHT_PIN].raw = 4_000
        self.machine.adcs[POT_PIN].raw = 320

    def read(self, refs: list[str]) -> dict[str, object]:
        result = self.gateway.call("read", {"refs": refs})
        values: dict[str, object] = {e["n"]: e.get("v", e.get("vb")) for e in result["pack"]}
        values.update({e["n"]: e["why"] for e in result.get("unknown", [])})
        return values

    def next_sample(self) -> None:
        self.clock.ms += SHTC3_PERIOD_MS


@pytest.fixture
def rig() -> SensorRig:
    rig = SensorRig()
    rig.gateway.pair()
    rig.gateway.hello()
    return rig


def test_read_sensors_reports_every_passive_sensor_and_drives_nothing(rig: SensorRig) -> None:
    assert rig.gateway.call("describe", {})["refs"] == SENSOR_REFS
    result = rig.gateway.call("read", {"refs": SENSOR_REFS})
    assert result["pack"] == [
        {"n": "soil_raw", "v": 24_718},
        {"n": "temperature", "v": 22.1},
        {"n": "humidity", "v": 46.0},
        {"n": "light_raw", "v": 4_000},
        {"n": "pot_raw", "v": 320},
        {"n": "button", "vb": False},
    ]
    sensor = rig.sensor
    assert sensor.commands == [sensor.WAKE, sensor.MEASURE, sensor.SLEEP]
    assert rig.waits == [SHTC3_WAKE_MS, SHTC3_MEASURE_MS] and not sensor.awake
    assert set(rig.machine.adcs) == {SOIL_PIN, LIGHT_PIN, POT_PIN}
    assert set(rig.machine.Pin.by_number) == {BRICKS_BUTTON_PIN, 4, 5}
    assert not rig.machine.Pin.outputs and not rig.machine.Timer.created
    assert rig.machine.frequencies == [100_000]
    for ref in ("lamp", "relay", "oled", "motor", "pump"):
        assert rig.gateway.admit(ref, "cannot-act")["reason"] == "unsupported"
    # One measurement serves both quantities for the whole period.
    rig.read(["temperature", "humidity"])
    assert sensor.measurements == 1
    rig.next_sample()
    rig.read(["humidity", "temperature"])
    assert sensor.measurements == 2
    assert set(rig.machine.bus.addresses) == {SHTC3_ADDRESS}


def test_read_sensors_reports_a_crc_failure_per_word_and_recovers(rig: SensorRig) -> None:
    rig.sensor.corrupt = {"temperature"}
    assert rig.read(["temperature", "humidity"]) == {"temperature": "fault", "humidity": 46.0}
    rig.next_sample()
    rig.sensor.corrupt = {"humidity"}
    assert rig.read(["temperature", "humidity"]) == {"temperature": 22.1, "humidity": "fault"}
    rig.next_sample()
    rig.sensor.corrupt = {"temperature", "humidity"}
    assert rig.read(["temperature", "humidity"]) == {"temperature": "fault", "humidity": "fault"}
    assert rig.board.seen["temperature"][:2] == (None, "fault")
    rig.next_sample()
    rig.sensor.corrupt = set()
    assert rig.read(["temperature", "humidity"]) == {"temperature": 22.1, "humidity": 46.0}
    assert rig.board.seen["humidity"][:2] == (46.0, None)
    assert set(rig.machine.bus.addresses) == {SHTC3_ADDRESS}


def test_read_sensors_reports_a_nack_as_no_response_and_recovers(rig: SensorRig) -> None:
    rig.sensor.nack = True
    expected = {"temperature": "no_response", "humidity": "no_response"}
    assert rig.read(["temperature", "humidity"]) == expected
    assert rig.read(["soil_raw", "pot_raw"]) == {"soil_raw": 24_718, "pot_raw": 320}
    rig.next_sample()
    rig.sensor.nack = False
    rig.sensor.temperature_raw = 0
    rig.sensor.humidity_raw = 65_535
    assert rig.read(["temperature", "humidity"]) == {
        "temperature": "out_of_range",
        "humidity": 100.0,
    }
    # A sensor that acknowledges its wake-up but not the read still gets its sleep command.
    rig.next_sample()
    commands = len(rig.sensor.commands)
    rig.sensor.drop_measure = True
    assert rig.read(["temperature"]) == {"temperature": "no_response"}
    sensor = rig.sensor
    assert sensor.commands[commands:] == [sensor.WAKE, sensor.MEASURE, sensor.SLEEP]
    assert not rig.sensor.awake
    assert set(rig.machine.bus.addresses) == {SHTC3_ADDRESS}


def test_read_sensors_soil_open_band_and_adc_faults(rig: SensorRig) -> None:
    soil, pot = rig.machine.adcs[SOIL_PIN], rig.machine.adcs[POT_PIN]
    soil.raw = OPEN_MAX
    pot.raw = None
    assert rig.read(["soil_raw", "pot_raw"]) == {
        "soil_raw": "open_circuit",
        "pot_raw": "no_response",
    }
    assert rig.board.seen["soil_raw"][:2] == (OPEN_MAX, "open_circuit")
    soil.raw = OPEN_MAX + 1
    pot.raw = 70_000
    assert rig.read(["soil_raw", "pot_raw"]) == {
        "soil_raw": OPEN_MAX + 1,
        "pot_raw": "out_of_range",
    }
    assert rig.board.seen["pot_raw"][:2] == (70_000, "out_of_range")
    with pytest.raises(ValueError, match="soil pin"):
        PicoBricksSensors(SensorMachine(), Clock(), lambda _: None, soil_pin=LIGHT_PIN)
    with pytest.raises(ValueError, match="soil open band"):
        PicoBricksSensors(SensorMachine(), Clock(), lambda _: None, soil_open_max=65_535)


def test_shtc3_crc_matches_the_datasheet_example() -> None:
    # Sensirion's worked example: 0xBEEF has CRC 0x92. The owner's ID read was 0x0887.
    assert shtc3_crc(b"\xbe\xef") == 0x92
    assert shtc3_word(0xBEEF) == b"\xbe\xef\x92"
    assert shtc3_crc(shtc3_word(0x0887)[:2]) == shtc3_word(0x0887)[2]


def test_read_sensors_status_screen_shares_the_bus_with_the_shtc3_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "framebuf", FRAMEBUF)
    rig = SensorRig(panel=True)
    panel = rig.machine.panel
    assert panel is not None and rig.status is not None
    rig.status.show_now(rig.status.BOOT)
    for _ in range(3_000):
        rig.port.firmware.step()
        rig.clock.ms += 1
    assert panel.text[2:7] == [
        "soil 24718 FRESH",
        "temp  22.1 FRESH",
        "hum   46.0 FRESH",
        "lght  4000 FRESH",
        "+2 more",
    ]
    rig.sensor.nack = True
    for _ in range(3_000):
        rig.port.firmware.step()
        rig.clock.ms += 1
    assert panel.text[3:5] == ["temp ----- UNKN", "hum  ----- UNKN"]
    assert rig.status.note is None
    assert set(rig.machine.bus.addresses) == {SHTC3_ADDRESS, OLED_ADDRESS}
    assert rig.machine.frequencies == [100_000, 200_000]


# The code the read-sensors build runs: its board classes, and the optional status screen.
SENSOR_CODE = {"boards.py": ("PicoBricksRead", "PicoBricksSensors", "SHTC3"), "status.py": ()}


def _transfer_addresses(path: Path, classes: tuple[str, ...]) -> list[str]:
    """The address argument of every I2C transfer in the named classes (or whole module)."""
    transfers = {
        "writeto",
        "writevto",
        "readfrom",
        "readfrom_into",
        "writeto_mem",
        "readfrom_mem",
        "readfrom_mem_into",
        "_read_into",  # SHTC3 binds its bus methods once, outside the read path.
    }
    tree = ast.parse(path.read_text())
    scopes: list[ast.AST] = [tree]
    if classes:
        scopes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in classes]
        assert len(scopes) == len(classes)
    found: list[str] = []
    for scope in scopes:
        shtc3 = isinstance(scope, ast.ClassDef) and scope.name == "SHTC3"
        bound = transfers | {"_write"} if shtc3 else transfers
        for node in ast.walk(scope):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute) and node.func.attr in bound:
                found.append(ast.unparse(node.args[0]))
            found.extend(
                ast.unparse(k.value) for k in node.keywords if k.arg in ("addr", "address")
            )
    return found


def test_plant_read_firmware_names_no_i2c_address_but_the_shtc3_and_the_panel() -> None:
    # The motor driver at 0x22 shares I2C0 on the later carrier. Only these two can be named.
    assert (SHTC3_ADDRESS, OLED_ADDRESS) == (0x70, 0x3C)
    for name, classes in SENSOR_CODE.items():
        addresses = _transfer_addresses(deploy.FIRMWARE / name, classes)
        assert addresses and set(addresses) <= {"SHTC3_ADDRESS", "OLED_ADDRESS"}, name


def test_read_sensors_bundle_takes_only_its_free_soil_pin(tmp_path: Path) -> None:
    profile = "picobricks-read-sensors"
    build_bundle(tmp_path / "plain", profile)
    build_bundle(tmp_path / "set", profile, soil_pin=SOIL_PIN, soil_open_max=OPEN_MAX)
    build_bundle(tmp_path / "screen", profile, status_oled=True)
    settings = json.loads((tmp_path / "set" / "pico-build.json").read_text())
    assert (settings["soil_pin"], settings["soil_open_max"]) == (SOIL_PIN, OPEN_MAX)
    assert (tmp_path / "screen" / "firmware/pico/status.py").is_file()
    for pin in (POT_PIN, LIGHT_PIN):
        with pytest.raises(ValueError, match="ADC pin"):
            build_bundle(tmp_path / f"pin-{pin}", profile, soil_pin=pin)
    with pytest.raises(ValueError, match="below ADC full scale"):
        build_bundle(tmp_path / "full-scale", profile, soil_open_max=65_535)
    manifest = json.loads(manifest_for(profile))
    units = {name: prop.get("unit") for name, prop in manifest["properties"].items()}
    assert units == {
        "soil_raw": None,
        "temperature": "Cel",
        "humidity": "%RH",
        "light_raw": None,
        "pot_raw": None,
        "button": None,
    }
    assert "actions" not in manifest


PULLED_OPEN_MAX = 1_000  # Scripted: above the fake's pulled-low open count, below soil.


def plant_board(profile: str, machine: SensorMachine, pull_down: bool) -> PicoBricksRead:
    if profile == "picobricks-read-sensors":
        return PicoBricksSensors(
            machine,
            Clock(),
            lambda _: None,
            soil_open_max=PULLED_OPEN_MAX,
            soil_pull_down=pull_down,
        )
    return PicoBricksRead(
        machine, Clock(), legacy=False, soil_open_max=PULLED_OPEN_MAX, soil_pull_down=pull_down
    )


@pytest.mark.parametrize("profile", ["picobricks-read-reduced", "picobricks-read-sensors"])
def test_soil_pull_down_follows_the_adc_and_holds_an_open_probe_in_the_band(profile: str) -> None:
    machine = SensorMachine()
    board = plant_board(profile, machine, pull_down=True)
    pins = machine.Pin
    assert pins.pulls[SOIL_PIN] == Pins.PULL_DOWN
    assert pins.log.index(("adc", SOIL_PIN)) < pins.log.index(("pin", SOIL_PIN))
    assert not pins.outputs
    soil = machine.adcs[SOIL_PIN]
    soil.raw = 24_718
    assert board.read("soil_raw") == (24_718, None)
    soil.open = True
    assert board.read("soil_raw") == (None, "open_circuit")
    assert board.seen["soil_raw"][:2] == (soil.pulled_low, "open_circuit")
    soil.open = False
    assert board.read("soil_raw") == (24_718, None)


@pytest.mark.parametrize("profile", ["picobricks-read-reduced", "picobricks-read-sensors"])
def test_without_the_pull_down_an_open_probe_floats_into_a_fresh_count(profile: str) -> None:
    # The fault the pull-down fixes: a floating open socket passes as a valid reading.
    machine = SensorMachine()
    board = plant_board(profile, machine, pull_down=False)
    assert SOIL_PIN not in machine.Pin.pulls
    soil = machine.adcs[SOIL_PIN]
    soil.open = True
    assert board.read("soil_raw") == (soil.floating, None)


def test_soil_pull_down_build_flag_round_trips_into_the_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for profile in deploy.PLANT_READS:
        plain, pulled = tmp_path / f"{profile}-plain", tmp_path / f"{profile}-pulled"
        build_bundle(plain, profile, soil_open_max=PULLED_OPEN_MAX)
        build_bundle(pulled, profile, soil_open_max=PULLED_OPEN_MAX, soil_pull_down=True)
        default = json.loads((plain / "pico-build.json").read_text())
        settings = json.loads((pulled / "pico-build.json").read_text())
        assert "soil_pull_down" not in default and settings["soil_pull_down"] is True
        assert settings["fw"] != default["fw"]
        manifest = (pulled / "manifest.json").read_bytes()
        assert manifest == (plain / "manifest.json").read_bytes() == manifest_for(profile)
    for profile in ("enviro-plus", "bench-led", "keypad-status-board"):
        with pytest.raises(ValueError, match="plant read profiles"):
            build_bundle(tmp_path / f"{profile}-pulled", profile, soil_pull_down=True)
    bundle = tmp_path / "cli"
    argv = [
        "deploy",
        "picobricks-read-sensors",
        str(bundle),
        "--soil-pin",
        "28",
        "--soil-open-max",
        str(PULLED_OPEN_MAX),
        "--soil-pull-down",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    deploy.main()
    assert "mpremote connect auto" in capsys.readouterr().out
    built = json.loads((bundle / "pico-build.json").read_text())
    assert (built["soil_pin"], built["soil_open_max"], built["soil_pull_down"]) == (
        SOIL_PIN,
        PULLED_OPEN_MAX,
        True,
    )


@pytest.mark.parametrize("profile", ["picobricks-read-reduced", "picobricks-read-sensors"])
def test_soil_takes_the_median_of_three_back_to_back_conversions(profile: str) -> None:
    machine = SensorMachine()
    board = plant_board(profile, machine, pull_down=True)
    soil = machine.adcs[SOIL_PIN]
    soil.open = True
    # One stray high conversion among three (scripted, shaped like the 27 Nov outliers).
    for samples in ([2_496, 290, 300], [290, 65_247, 300], [290, 300, 2_496]):
        soil.queue = list(samples)
        soil.conversions = 0
        assert board.read("soil_raw") == (None, "open_circuit")
        assert soil.conversions == 3 and not soil.queue
        assert board.seen["soil_raw"][:2] == (sorted(samples)[1], "open_circuit")
    # Two high conversions are a reading.
    soil.queue = [24_000, 290, 24_718]
    assert board.read("soil_raw") == (24_000, None)
    assert board.seen["soil_raw"][:2] == (24_000, None)
    # A failure on any of the three loses the whole read.
    for failed in range(3):
        failing: list[int | None] = [24_718, 24_718, 24_718]
        failing[failed] = None
        soil.queue = failing
        assert board.read("soil_raw") == (None, "no_response")
        assert board.seen["soil_raw"][:2] == (None, "no_response")
    soil.queue = []
    # Light and pot stay single conversions.
    light = machine.adcs.get(LIGHT_PIN)
    if light is not None:
        light.conversions = 0
        board.read("light_raw")
        assert light.conversions == 1
