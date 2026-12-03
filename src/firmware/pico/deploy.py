"""Build a local Pico bundle and print the commands an owner can review."""

import argparse
import hashlib
import json
import shlex
import shutil
from pathlib import Path

from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    DHT_PIN,
    ENVIRO_BUTTON_PIN,
    LAMP_PIN,
    LIGHT_PIN,
    OLED_ENABLE_PIN,
    OLED_SCL_PIN,
    OLED_SDA_PIN,
    POT_PIN,
    RELAY_PIN,
    SENSORS_SOIL_PINS,
    SHTC3_SCL_PIN,
    SHTC3_SDA_PIN,
    SOIL_ADC_PINS,
    SOIL_PIN,
    STOP_SENSE_PIN,
)
from firmware.pico.keypad import (
    KEYPAD_BUTTONS,
    KEYPAD_CLOCK_PIN,
    KEYPAD_DATA_PIN,
    KEYPAD_ENABLE_PIN,
    KEYPAD_SCL_PIN,
    KEYPAD_SDA_PIN,
    KEYPAD_SELECT_PIN,
)
from firmware.pico.limits import (
    ACTUATION,
    KEYPAD,
    KEYPAD_MAX_ON_MS,
    KEYPAD_MESSAGES,
    KEYPAD_MIN_ON_MS,
    LAMP,
    LAMP_MAX_ON_MS,
    OLED,
    OLED_MAX_ON_MS,
    OLED_MESSAGES,
    OLED_MIN_ON_MS,
    RELAY,
)
from firmware.pico.pico2w import RESERVED_PINS

SOURCE = Path(__file__).resolve().parents[2]
FIRMWARE = SOURCE / "firmware" / "pico"
PLANT_READS = ("picobricks-read-legacy", "picobricks-read-reduced", "picobricks-read-sensors")
# Soil GPIOs each read profile can take through --soil-pin.
SOIL_PINS = {"picobricks-read-reduced": SOIL_ADC_PINS, "picobricks-read-sensors": SENSORS_SOIL_PINS}
PROFILES = (
    *PLANT_READS,
    "enviro-plus",
    "bench-led",
    "picobricks",
    "oled-notice",
    "keypad-status-board",
)
BOARDS = ("pico", "pico2w")  # Pico H (RP2040), Pico 2 W (RP2350 with CYW43439)


def profile_pins(
    profile: str, relay: bool = False, *, soil_pin: int | None = None, status_oled: bool = False
) -> dict[int, str]:
    """Name every GPIO a profile's firmware claims, so a board variant can refuse a clash."""
    pins: dict[int, str]
    if profile in ("picobricks", "picobricks-read-legacy"):
        pins = {
            SOIL_PIN: "soil ADC",
            LIGHT_PIN: "light ADC",
            DHT_PIN: "DHT11",
            BRICKS_BUTTON_PIN: "pairing button",
        }
    elif profile == "picobricks-read-reduced":
        pins = {SOIL_PIN if soil_pin is None else soil_pin: "soil ADC"}
        pins[BRICKS_BUTTON_PIN] = "pairing button"
    elif profile == "picobricks-read-sensors":
        pins = {
            SOIL_PIN if soil_pin is None else soil_pin: "soil ADC",
            LIGHT_PIN: "light ADC",
            POT_PIN: "potentiometer ADC",
            SHTC3_SDA_PIN: "I2C SDA",
            SHTC3_SCL_PIN: "I2C SCL",
            BRICKS_BUTTON_PIN: "pairing button",
        }
    elif profile == "enviro-plus":
        pins = {4: "I2C SDA", 5: "I2C SCL", ENVIRO_BUTTON_PIN: "pairing button"}
    elif profile == "bench-led":
        pins = {LAMP_PIN: "LED output"}
    elif profile == "oled-notice":
        pins = {OLED_ENABLE_PIN: "display gate", OLED_SDA_PIN: "I2C SDA", OLED_SCL_PIN: "I2C SCL"}
    elif profile == "keypad-status-board":
        pins = {
            KEYPAD_ENABLE_PIN: "keypad gate",
            KEYPAD_SDA_PIN: "I2C SDA",
            KEYPAD_SCL_PIN: "I2C SCL",
            KEYPAD_SELECT_PIN: "SPI select",
            KEYPAD_CLOCK_PIN: "SPI clock",
            KEYPAD_DATA_PIN: "SPI data",
        }
    else:
        raise ValueError("unknown Pico profile")
    if profile in ("bench-led", "oled-notice", "keypad-status-board"):
        pins[BRICKS_BUTTON_PIN] = "pairing button"
    if profile in ("picobricks", "bench-led", "oled-notice", "keypad-status-board"):
        pins[STOP_SENSE_PIN] = "stop sense"
    if profile == "picobricks":
        pins[LAMP_PIN] = "lamp output"
        if relay:
            pins[RELAY_PIN] = "relay output"
    if status_oled:
        pins[OLED_SDA_PIN] = "I2C SDA"
        pins[OLED_SCL_PIN] = "I2C SCL"
    return pins


def manifest_for(profile: str, relay: bool = False) -> bytes:
    """Build a manifest from the selected sensors and the fixed limits sheet."""
    if relay and profile != "picobricks":
        raise ValueError("only the original picobricks profile supports --enable-relay")
    if profile in ("picobricks", "picobricks-read-legacy"):
        title = "PicoBricks plant node"
        quantities = {"soil_raw": "", "light_raw": "", "temperature": "Cel", "humidity": "%RH"}
    elif profile == "picobricks-read-reduced":
        title = "PicoBricks plant node (reduced)"
        quantities = {"soil_raw": ""}
    elif profile == "picobricks-read-sensors":
        title = "PicoBricks plant node (all passive sensors)"
        quantities = {
            "soil_raw": "",
            "temperature": "Cel",
            "humidity": "%RH",
            "light_raw": "",
            "pot_raw": "",
        }
    elif profile == "bench-led":
        title = "Owner-confirmed dry bench LED"
        quantities = {}
    elif profile == "oled-notice":
        title = "Owner-confirmed PicoBricks notice display"
        quantities = {}
    elif profile == "keypad-status-board":
        title = "Owner-confirmed RGB keypad status board"
        quantities = {}
    elif profile == "enviro-plus":
        title = "Pico Enviro+ room node"
        quantities = {
            "temperature": "Cel",
            "humidity": "%RH",
            "pressure": "Pa",
            "gas_resistance": "Ohm",
            "illuminance": "lx",
        }
    else:
        raise ValueError("unknown Pico profile")
    properties: dict[str, dict[str, object]] = {
        name: {
            "type": "number" if unit else "integer",
            "readOnly": True,
            "nm:type": "measure",
            "nm:kind": "measured",
            "nm:fresh": {"period_s": 2, "max_age_s": 4},
            **({"unit": unit} if unit else {}),
        }
        for name, unit in quantities.items()
    }
    properties["button"] = {
        "type": "boolean",
        "readOnly": True,
        "nm:type": "state",
        "nm:kind": "measured",
        "nm:fresh": {"period_s": 0.25, "max_age_s": 1},
    }
    if profile == "keypad-status-board":
        button = properties.pop("button")
        properties.update(dict.fromkeys(KEYPAD_BUTTONS, button))
    manifest: dict[str, object] = {
        "title": title,
        "version": {"model": f"nm-{profile}@0.1.0"},
        "properties": properties,
    }
    if profile in ("picobricks", "bench-led"):
        interlocks = ["series_stop"]
        if profile == "bench-led":
            interlocks.append("owner_enable")
        actions: dict[str, object] = {
            "lamp": {
                "nm:type": "pulse",
                "nm:limits": LAMP,
                "nm:safe": "off",
                "nm:done": "self_ending",
                "nm:stop": ACTUATION,
                "nm:interlocks": interlocks,
                **({"nm:couples": ["light_raw"]} if profile == "picobricks" else {}),
                "input": {
                    "type": "object",
                    "required": ["for_ms"],
                    "properties": {
                        "for_ms": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": LAMP_MAX_ON_MS,
                            "unit": "ms",
                        }
                    },
                },
            }
        }
        if relay:
            actions["relay"] = {
                "nm:type": "switch",
                "nm:limits": RELAY,
                "nm:safe": "off",
                "nm:done": "none",
                "nm:stop": ACTUATION,
                "nm:interlocks": ["series_stop"],
                "input": {
                    "type": "object",
                    "required": ["on"],
                    "properties": {"on": {"type": "boolean"}},
                },
            }
        manifest["actions"] = actions
    elif profile in ("oled-notice", "keypad-status-board"):
        if profile == "oled-notice":
            ref, ready = "oled", "notice_ready"
            messages, limits = list(OLED_MESSAGES), OLED
            minimum, maximum = OLED_MIN_ON_MS, OLED_MAX_ON_MS
        else:
            ref, ready = "pads", "pads_ready"
            messages, limits = list(KEYPAD_MESSAGES), KEYPAD
            minimum, maximum = KEYPAD_MIN_ON_MS, KEYPAD_MAX_ON_MS
        manifest["actions"] = {
            ref: {
                "nm:type": "show",
                "nm:show": {"messages": messages},
                "nm:limits": limits,
                "nm:safe": "blank",
                "nm:done": "self_ending",
                "nm:stop": ACTUATION,
                "nm:interlocks": ["series_stop", "owner_enable", ready],
                "input": {
                    "type": "object",
                    "required": ["msg", "for_ms"],
                    "properties": {
                        "msg": {"enum": messages},
                        "for_ms": {
                            "type": "integer",
                            "minimum": minimum,
                            "maximum": maximum,
                            "unit": "ms",
                        },
                    },
                },
            }
        }
    return (json.dumps(manifest, separators=(",", ":")) + "\n").encode()


def build_bundle(
    output: Path,
    profile: str,
    relay: bool = False,
    *,
    soil_pin: int | None = None,
    soil_open_max: int | None = None,
    status_oled: bool = False,
    soil_pull_down: bool = False,
    board: str = "pico",
) -> None:
    """Copy C1 verbatim into a new, self-contained on-board file tree."""
    manifest = manifest_for(profile, relay)
    if board not in BOARDS:
        raise ValueError("unknown board variant")
    if board == "pico2w" and soil_pull_down:
        raise ValueError(
            "--soil-pull-down needs an internal pull-down, which the Pico 2 W lacks (RP2350-E9)"
        )
    config: dict[str, str | int | bool] = {"board": profile, "relay": relay}
    if soil_pin is not None:
        if soil_pin not in SOIL_PINS.get(profile, ()):
            raise ValueError(
                "--soil-pin is for the reduced or sensor read profiles and a free Pico ADC pin"
            )
        config["soil_pin"] = soil_pin
    if soil_open_max is not None:
        if profile not in PLANT_READS or not 0 <= soil_open_max < 65535:
            raise ValueError("--soil-open-max is for plant reads and must be below ADC full scale")
        config["soil_open_max"] = soil_open_max
    if soil_pull_down:
        # Off by default, so earlier bundles and every manifest stay byte-identical.
        if profile not in PLANT_READS:
            raise ValueError("--soil-pull-down is for the PicoBricks plant read profiles")
        config["soil_pull_down"] = True
    files = [
        (FIRMWARE / "main.py", "main.py"),
        (FIRMWARE / "bench.py", "firmware/pico/bench.py"),
        (FIRMWARE / "keypad.py", "firmware/pico/keypad.py"),
        (FIRMWARE / "boards.py", "firmware/pico/boards.py"),
        (FIRMWARE / "limits.py", "firmware/pico/limits.py"),
        (SOURCE / "neuromast/node/core.py", "neuromast/node/core.py"),
    ]
    if status_oled:
        # The onboard panel is the firmware's own: the manifest is unchanged and exports no display.
        if profile not in PLANT_READS:
            raise ValueError("--status-oled is for the PicoBricks plant read profiles")
        config["status_oled"] = True
        files.append((FIRMWARE / "status.py", "firmware/pico/status.py"))
    if board == "pico2w":
        claimed = profile_pins(profile, relay, soil_pin=soil_pin, status_oled=status_oled)
        for number in RESERVED_PINS:
            if number in claimed:
                raise ValueError(
                    f"GP{number} ({claimed[number]}) belongs to the Pico 2 W wireless chip"
                )
        # A Pico H bundle gains no key, so its digest is unchanged.
        config["variant"] = board
        files[0] = (FIRMWARE / "main.py", "firmware/pico/main.py")
        files.append((FIRMWARE / "pico2w_main.py", "main.py"))
        files.append((FIRMWARE / "pico2w.py", "firmware/pico/pico2w.py"))
    output.mkdir(parents=True)
    (output / "manifest.json").write_bytes(manifest)
    for name in ("firmware", "firmware/pico", "neuromast", "neuromast/node"):
        package = output / name
        package.mkdir()
        (package / "__init__.py").write_bytes(b"")
    for path, target in files:
        shutil.copyfile(path, output / target)
    fingerprints = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in output.rglob("*")
        if path.is_file()
    }
    content = json.dumps([config, fingerprints], sort_keys=True, separators=(",", ":")).encode()
    config["fw"] = "sha256:" + hashlib.sha256(content).hexdigest()
    (output / "pico-build.json").write_text(json.dumps(config) + "\n", encoding="utf-8")


def main() -> None:
    """Print a deployment sequence without opening a port or running mpremote."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("output", type=Path, help="new local directory for the assembled bundle")
    parser.add_argument("--port", default="auto", help="mpremote connect selector")
    parser.add_argument(
        "--board",
        choices=BOARDS,
        default="pico",
        help="pico: Pico H (RP2040); pico2w: Pico 2 W (RP2350), active-low stop wiring",
    )
    parser.add_argument(
        "--enable-relay",
        action="store_true",
        help="add the relay to the original picobricks profile",
    )
    parser.add_argument(
        "--soil-pin", type=int, help="verified ADC GPIO for the reduced or sensor read profile"
    )
    parser.add_argument(
        "--soil-open-max", type=int, help="measured upper bound of the open ADC band"
    )
    parser.add_argument(
        "--soil-pull-down",
        action="store_true",
        help="enable the internal pull-down on the soil pin so an open probe reads low",
    )
    parser.add_argument(
        "--status-oled",
        action="store_true",
        help="show the node's own status on the onboard OLED (plant read profiles; default off)",
    )
    args = parser.parse_args()
    output = Path(args.output).resolve()
    port = str(args.port)
    profile = str(args.profile)
    try:
        build_bundle(
            output,
            profile,
            bool(args.enable_relay),
            soil_pin=args.soil_pin,
            soil_open_max=args.soil_open_max,
            status_oled=bool(args.status_oled),
            soil_pull_down=bool(args.soil_pull_down),
            board=str(args.board),
        )
    except (ValueError, OSError) as error:
        parser.error(str(error))
    command = ["mpremote", "connect", port]
    for operation in (
        ["cp", "-r", str(output / "firmware"), str(output / "neuromast"), ":/"],
        ["cp", str(output / "manifest.json"), str(output / "pico-build.json"), ":/"],
        ["cp", str(output / "main.py"), ":/main.py"],
        ["reset"],
    ):
        print(shlex.join(command + operation))


if __name__ == "__main__":
    main()
