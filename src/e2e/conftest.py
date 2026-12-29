"""Require a per-invocation opt-in before a test can access a board.

Pass `--board pico`, `--board esp32` or `--board jetson` on the command line. Environment
variables only supply paths; they never enable a board test.
"""

import os
from pathlib import Path

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--fleet-ollama-port",
        type=int,
        default=None,
        help="run the scripted mixed fleet against an existing local Ollama model",
    )
    parser.addoption(
        "--board",
        action="store",
        choices=("pico", "esp32", "jetson"),
        default=None,
        help="allow board tests for this one board on this invocation",
    )


def _require_board(request: pytest.FixtureRequest, board: str) -> None:
    if request.config.getoption("--board") != board:
        pytest.skip(f"board test: pass --board {board} on this invocation")


@pytest.fixture
def pico_port(request: pytest.FixtureRequest) -> str:
    _require_board(request, "pico")
    port = os.environ.get("NEUROMAST_E2E_PICO")
    if not port:
        pytest.skip("set NEUROMAST_E2E_PICO to the Pico serial path")
    return port


@pytest.fixture
def jetson_config(request: pytest.FixtureRequest) -> Path:
    _require_board(request, "jetson")
    config = os.environ.get("NEUROMAST_E2E_JETSON")
    if not config:
        pytest.skip("set NEUROMAST_E2E_JETSON to the live camera config")
    return Path(config)


@pytest.fixture
def esp32_opt_in(request: pytest.FixtureRequest) -> None:
    _require_board(request, "esp32")
