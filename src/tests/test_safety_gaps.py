"""The safety page lists a gap as not built for as long as the code leaves it unbuilt."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
CONSOLE = SRC / "neuromast" / "gateway" / "console.py"
READS = re.compile(r"""\[["']status_every_s["']\]|get\(["']status_every_s["']""")


def not_built() -> str:
    """The safety page's list of what is not built or not proven."""
    text = (SRC / "docs" / "safety.md").read_text()
    return text.split("## What is not built or not proven", 1)[1].split("\n#", 1)[0]


def test_console_pairing_is_listed_while_the_console_cannot_pair() -> None:
    console = CONSOLE.read_text()
    routes = set(re.findall(r'if path == "(/[\w-]+)"', console))
    assert routes and not any("pair" in route for route in routes)
    assert "pair" not in console.lower()
    gaps = not_built()
    assert "console" in gaps and "pair" in gaps
    for command in ("neuromast.bookcase.owner pair", "bench_route.py pair"):
        assert command in gaps


def test_the_scheduled_status_is_listed_while_no_code_reads_status_every_s() -> None:
    readers = [path for path in (SRC / "neuromast").rglob("*.py") if READS.search(path.read_text())]
    assert readers == []
    assert "`status_every_s`" in not_built()
