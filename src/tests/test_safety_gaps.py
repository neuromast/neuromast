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


def test_scheduled_status_has_one_policy_reader_and_lists_its_remaining_limits() -> None:
    root = SRC / "neuromast"
    readers = {
        path.relative_to(root) for path in root.rglob("*.py") if READS.search(path.read_text())
    }
    assert readers == {Path("gateway/attention.py")}
    gateway = (root / "gateway" / "gateway.py").read_text()
    assert "self.attention.scheduled_status(" in gateway
    assert "self.attention.status_visible(" in gateway
    assert "self.attention.status_deliverable(" in gateway
    safety = (SRC / "docs" / "safety.md").read_text()
    status = safety.split("### Scheduled status", 1)[1].split("\n#", 1)[0]
    assert "`status_every_s`" in status and "registered primary route" in status
    assert "no wake allowance" in status and "purchase isolation" in status
    assert "tests/gateway/test_periodic_status.py" in status
    assert "tests/mcp/test_channel_sp30.py" in status
    gaps = not_built()
    assert "`status_every_s`" in gaps and "scheduled status is not built" not in gaps
    assert "A stopped gateway cannot report its own outage" in gaps
    assert "a gateway failure from a route or reader failure" in gaps
    assert "independent monitor" in gaps
