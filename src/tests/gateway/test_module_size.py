"""Gateway modules stay small enough to read whole: under 900 lines each."""

from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[2] / "neuromast" / "gateway"
LIMIT = 900
# Still to be split.
ALLOWED = {"gateway.py", "executor.py"}


def test_every_gateway_module_is_under_the_line_limit() -> None:
    sizes = {
        path.name: len(path.read_text().splitlines())
        for path in GATEWAY.glob("*.py")
        if path.name not in ALLOWED
    }
    assert sizes and {name: n for name, n in sizes.items() if n >= LIMIT} == {}
