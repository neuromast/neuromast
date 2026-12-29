"""`nm-sim`: run the simulated plant node on stdin and stdout, or on a pseudo-terminal."""

import argparse
import os
import select
import tty
from pathlib import Path

from neuromast.contract.ticks import TICK_MOD

from .plant import soil_count
from .port import FileStore, Memory, RealClock, SimPort


def _count(text: str) -> int:
    count = int(text)
    if count < 0:
        raise ValueError("a count is 0 or more")
    return count


def _tick(text: str) -> int:
    tick = int(text)
    if not 0 <= tick < TICK_MOD:
        raise argparse.ArgumentTypeError(f"starting uptime must be in 0..{TICK_MOD - 1} ms")
    return tick


def add_fixtures(parser: argparse.ArgumentParser) -> None:
    """The simulator's fixtures, shared by `nm-sim` and `neuromast serve --sim`. Simulated."""
    parser.add_argument(
        "--soil",
        type=soil_count,
        metavar="COUNT|open",
        help="the soil probe's raw count, or open for an unplugged probe",
    )
    parser.add_argument(
        "--local-stop",
        action="store_true",
        help="press the simulated local stop once the node has an authenticated session",
    )
    parser.add_argument(
        "--lose-reply",
        type=_count,
        nargs="?",
        const=1,
        default=0,
        metavar="N",
        help="drop N replies (1 if not given), starting with the reply to the next write",
    )
    parser.add_argument(
        "--tick",
        type=_tick,
        default=0,
        metavar="MS",
        help=(
            f"simulated node uptime at start, 0 to {TICK_MOD - 1} ms. "
            "At 60000 ms or more the node starts past the boot inhibit."
        ),
    )


def port(args: argparse.Namespace) -> SimPort:
    """The simulated node the parsed arguments describe."""
    store = FileStore(args.state) if args.state else Memory()
    made = SimPort(RealClock(args.tick), store, lose_reply=args.lose_reply)
    if args.soil is not None:
        made.plant.soil = args.soil
    if args.window:
        made.node.open_window()
    return made


def parser() -> argparse.ArgumentParser:
    """`nm-sim`'s options."""
    made = argparse.ArgumentParser(prog="nm-sim", description=__doc__)
    made.add_argument("--pty", action="store_true", help="serve on a pseudo-terminal")
    made.add_argument("--state", type=Path, help="keep S, the boot count and latches here")
    made.add_argument("--window", action="store_true", help="press the pairing button at start")
    add_fixtures(made)
    return made


def main(argv: list[str] | None = None) -> None:
    """Serve one simulated node until its input closes."""
    args = parser().parse_args(argv)
    try:
        node = port(args)
    except ValueError as error:
        raise SystemExit(f"nm-sim: {error}") from None
    except OSError:
        raise SystemExit(
            "nm-sim: cannot open private state. Check the file owner and mode 600"
        ) from None
    source = sink = 0
    if args.pty:
        source, device = os.openpty()
        tty.setraw(device)
        sink = source
        print(os.ttyname(device), flush=True)
    else:
        sink = 1
    while True:
        if select.select([source], [], [], 0.02)[0]:
            data = os.read(source, 4096)
            if not data:
                return
            node.write(data)
            if args.local_stop and node.node.session is not None:
                node.press_local_stop()
                args.local_stop = False
        out = node.read()
        if out:
            os.write(sink, out)


if __name__ == "__main__":
    main()
