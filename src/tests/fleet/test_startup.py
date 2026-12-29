"""Guard startup work by the dependencies a fresh interpreter loads, independent of CPU speed."""

import subprocess
import sys
from importlib import import_module
from pathlib import Path

from neuromast import fleet, gateway, mcp


def test_discovery_and_standalone_server_skip_unrelated_stacks(tmp_path: Path) -> None:
    code = """
import sys
from neuromast.cli import main
import neuromast.fleet.config

assert main(["fleet", "discover"]) == 0
assert "neuromast.fleet.runtime" not in sys.modules
assert "pydantic" not in sys.modules
assert "mcp" not in sys.modules

import neuromast.fleet.server
assert "neuromast.gateway.gateway" not in sys.modules
assert "neuromast.gateway.authority" not in sys.modules
assert "neuromast.mcp.server" not in sys.modules
assert "neuromast.conformance.transport" not in sys.modules
"""
    subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=60,
    )


def test_public_exports_remain_discoverable_and_identical() -> None:
    for package in (fleet, gateway, mcp):
        assert set(package.__all__) <= set(dir(package))
        for name in package.__all__:
            value = getattr(package, name)
            assert value is getattr(import_module(value.__module__), name)
        assert not hasattr(package, "no_such_export")
