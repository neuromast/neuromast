"""Check command startup in a fresh interpreter without relying on wall-clock limits."""

import os
import subprocess
import sys
from pathlib import Path


def test_agent_setup_skips_conformance_data_and_server_dependencies(tmp_path: Path) -> None:
    code = """
import sys
from neuromast.cli import DEFAULT_VECTORS, main

assert main(["agent", "setup", "codex"]) == 0
assert "neuromast.data" not in sys.modules
assert "neuromast.fleet.runtime" not in sys.modules
assert "pydantic" not in sys.modules
assert "mcp" not in sys.modules

from neuromast.data import VECTORS
assert DEFAULT_VECTORS == VECTORS
"""
    subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path)},
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=60,
    )
