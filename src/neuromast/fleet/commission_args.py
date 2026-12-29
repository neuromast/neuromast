"""Commissioning arguments are also needed when printing help for unrelated commands."""

import argparse


def configure(parser: argparse.ArgumentParser) -> None:
    parser.allow_abbrev = False
    parser.description = (
        "Check the current Linux host and rehearse a proposed program. "
        "Only --identify-dedicated interrupts a board. No approval, deployment or model calls."
    )
    parser.add_argument(
        "--save", action="store_true", help="stage the proposal in a new private fleet home"
    )
    parser.add_argument(
        "--host",
        choices=("pi_zero_2w", "jetson", "linux"),
        help="require this detected host profile",
    )
    parser.add_argument(
        "--interval", type=int, default=60, help="seconds between cycles, 10 to 1800, default 60"
    )
    usb = parser.add_argument_group(
        "Dedicated MicroPython boards",
        "Repeat for each board and sensor. Families are pico, esp32 (classic), "
        "esp32-c3 and esp32-s3. Pins are GPIO numbers. Check the exact carrier first.",
    )
    usb.add_argument(
        "--board",
        nargs=4,
        action="append",
        metavar=("NAME", "FAMILY", "PORT", "UID"),
        help="register a previously identified board without opening its port",
    )
    usb.add_argument(
        "--identify-dedicated",
        nargs=3,
        action="append",
        metavar=("NAME", "FAMILY", "PORT"),
        help="interrupt the dedicated USB board to verify its UID and family, even in preview",
    )
    for mode, meaning in (
        ("adc", "analog input"),
        ("digital", "digital input"),
        ("dht22", "air temperature and humidity"),
    ):
        usb.add_argument(
            "--" + mode,
            nargs=3,
            action="append",
            metavar=("BOARD", "NAME", "PIN"),
            help="read " + meaning,
        )
    usb.add_argument(
        "--shtc3",
        nargs=4,
        action="append",
        metavar=("BOARD", "NAME", "SDA", "SCL"),
        help="read temperature and humidity on the specified bus",
    )
    usb.add_argument(
        "--calibrate",
        nargs=4,
        action="append",
        metavar=("NAME", "WET", "DRY", "OPEN_MAX"),
        help="scale measured ADC endpoints to a dry index, use none without a distinct open band",
    )
    inputs = parser.add_argument_group("Other inputs")
    inputs.add_argument(
        "--gpio",
        nargs=5,
        action="append",
        metavar=("NAME", "CHIP", "OFFSET", "LINE", "ACTIVE"),
        help="match an unused named Linux input by metadata, active low or high",
    )
    inputs.add_argument(
        "--peer",
        nargs=5,
        action="append",
        metavar=("NAME", "ALIAS", "SSH_CONFIG", "REVISION", "STEP"),
        help="bind a reading to a pinned snapshot on another site",
    )
    inputs.add_argument(
        "--sensor",
        nargs=5,
        action="append",
        metavar=("NAME", "EXECUTABLE", "SHA256", "OUTPUT", "UNIT"),
        help="pin a read-only adapter without running it, output number, boolean or text, "
        "unit such as Cel or none",
    )
    model = parser.add_argument_group("Advisory checks")
    model.add_argument(
        "--above",
        nargs=2,
        metavar=("STEP", "LIMIT"),
        help="flag a numeric result above the chosen limit",
    )
    model.add_argument(
        "--model",
        nargs=2,
        metavar=("TAG", "SHA256"),
        help="test a pinned model and summarize the chosen flag or the low memory flag",
    )
    model.add_argument("--ollama-port", type=int, help="local Ollama port")
    model.add_argument(
        "--managed-ollama",
        nargs=3,
        metavar=("EXECUTABLE", "SHA256", "MODELS_DIR"),
        help="register a dedicated Ollama runtime on a separate port",
    )
    model.add_argument("--require-gpu", action="store_true", help="require GPU allocation evidence")
    model.add_argument("--allow-pull", action="store_true", help="permit a pull after approval")
