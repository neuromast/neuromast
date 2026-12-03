"""Write the read-only wiring check for one ADC pin and print the commands that run it from RAM.

It opens no port. The printed `mpremote run` sends the check to the board's RAM, where it reads
the pin with each internal pull and prints whether anything is connected; nothing is copied to
flash. The soft reset is its own command: chained after `mount` in one mpremote call it raised
`NameError` on the owner's Mac (real, 27 Nov).
"""

import argparse
import shlex
from pathlib import Path

from firmware.pico.deploy import BOARDS
from firmware.pico.wiring_check import ADC_PINS

SOURCE = Path(__file__).with_name("wiring_check.py")
DEFAULT = "\nPIN = 28  #"


def write_check(output: Path, pin: int, board: str = "pico") -> Path:
    """Copy the check with `PIN` set to this pin, into a directory of the owner's choosing."""
    if board not in BOARDS:
        raise ValueError("unknown board variant")
    if board == "pico2w":
        raise ValueError(
            "the pull test needs the internal pull-down, which the Pico 2 W lacks (RP2350-E9);"
            " meter the pin instead"
        )
    if pin not in ADC_PINS:
        raise ValueError("choose one of the Pico ADC pins GP26, GP27 or GP28")
    source = SOURCE.read_text(encoding="utf-8")
    assert source.count(DEFAULT) == 1
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"wiring_check_gp{pin}.py"
    target.write_text(source.replace(DEFAULT, f"\nPIN = {pin}  #"), encoding="utf-8")
    return target


def commands(port: str, script: Path) -> list[str]:
    """Run the check from RAM, then soft-reset as a separate mpremote call."""
    connect = ["mpremote", "connect", port]
    return [shlex.join([*connect, "run", str(script)]), shlex.join([*connect, "soft-reset"])]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pin", type=int, help="verified Pico ADC GPIO: 26, 27 or 28")
    parser.add_argument("output", type=Path, help="local directory for the check script")
    parser.add_argument("--port", default="auto", help="mpremote connect selector")
    parser.add_argument("--board", choices=BOARDS, default="pico")
    args = parser.parse_args()
    try:
        script = write_check(Path(args.output).resolve(), int(args.pin), str(args.board))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    for line in commands(str(args.port), script):
        print(line)


if __name__ == "__main__":
    main()
