"""Replay the gateway side against independent simulated equipment."""

from pathlib import Path

import pytest

from neuromast.adapters.config import VECTORS, decode, validator
from neuromast.adapters.instrument import Journal
from neuromast.adapters.simulators import (
    PRINTER,
    SPECTRO,
    TRAY,
    SimInstrument,
    SimTray,
    installation,
)


@pytest.mark.parametrize("name", [PRINTER, SPECTRO, TRAY])
def test_wire(name: str, tmp_path: Path) -> None:
    install = installation(name)
    journal = Journal(tmp_path / "state.db")
    node = SimTray(install) if name == TRAY else SimInstrument(install, journal)
    pending: list[bytes] = []
    try:
        for raw in (VECTORS / "stdio-instrument.jsonl").read_bytes().splitlines():
            row = decode(raw)
            if row["fixture"] != name:
                continue
            if row["dir"] == ">":
                assert not pending
                pending = node.exchange(row["line"].encode())
            elif row["dir"] == "!":
                assert not pending
            else:
                response = pending.pop(0)
                assert response.decode() == row["line"], row["n"]
                assert validator("message-stdio").is_valid(decode(response))
        assert not pending
    finally:
        journal.db.close()
