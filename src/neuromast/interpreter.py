"""Keep an isolated agent connection isolated across Python child processes."""

import sys


def module(name: str, *args: str) -> list[str]:
    return [sys.executable, *(["-I"] if sys.flags.isolated else []), "-m", name, *args]
