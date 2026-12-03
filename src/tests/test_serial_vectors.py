"""The node core, behind the simulator's byte stream, reproduces every line of serial-nm05.jsonl."""

import json
from collections.abc import Callable
from typing import Any

from neuromast.sim.port import Clock, Memory, SimPort

from .support import SERIAL


class Dice:
    """The node's scripted random source: its hello nonces and admission nonces, in order."""

    def __init__(self) -> None:
        results = [json.loads(row["json"]).get("result", {}) for row in SERIAL]
        self.nd = [bytes.fromhex(r["nd"]) for r in results if "nd" in r]
        self.nonce = [bytes.fromhex(r["nonce"]) for r in results if "nonce" in r]

    def __call__(self, size: int) -> bytes:
        return (self.nd if size == 16 else self.nonce).pop(0)


def lost(port: SimPort, at: int, what: str) -> None:
    """Let the node send one line nobody receives."""
    port.clock.ms = at
    assert what in port.read().decode()


def replay() -> list[tuple[dict[str, Any], bytes]]:
    """Drive the scripted world and gateway; pair each vector row with what the node did."""
    store = Memory()
    store.save({"boot": 6})
    port = SimPort(Clock(), store, Dice())
    port.node.seq = 26
    port.clock.ms = 92000
    port.node.open_window()
    sent: list[bytes] = []

    def cover(state: str) -> None:
        port.plant.cover = state

    def soil(raw: int | None) -> None:
        port.plant.soil = raw

    def power_cut() -> None:
        assert '"cmd":"c24","state":"running"' in sent.pop().decode()
        port.reboot()

    def wiped() -> None:
        port.reboot()
        port.node.wipe()

    world: dict[int, Callable[[], None]] = {
        74: lambda: lost(port, 140101, '"cmd":"c18","state":"completed"'),
        79: lambda: soil(None),
        136: lambda: soil(24650),
        169: lambda: cover("open"),
        183: lambda: cover("closed"),
        196: lambda: cover("open"),
        203: lambda: cover("closed"),
        223: port.reboot,
        235: power_cut,
        241: wiped,
    }
    unasked: dict[int, Callable[[], list[bytes]]] = {
        78: lambda: port.node.report(["soil_raw"]),
        102: lambda: port.node.report(["soil_raw"]),
        222: lambda: port.node.local_stop("glow", True),
        231: lambda: port.node.local_stop("lamp", False),
    }
    done: list[tuple[dict[str, Any], bytes]] = []
    for row in SERIAL:
        n: int = row["n"]
        if n in world:
            world[n]()
        port.clock.ms = row["at"]
        if row["dir"] == ">":
            assert not sent, f"row {n}: unexpected {sent}"
            port.write(row["line"].encode())
            sent = port.read().splitlines(keepends=True)
            done.append((row, b"".join(sent)))
        else:
            sent += unasked[n]() if n in unasked else port.read().splitlines(keepends=True)
            done.append((row, sent.pop(0) if sent else b""))
    assert not sent
    return done


def test_every_line() -> None:
    done = replay()
    assert len(done) == 243
    for row, got in done:
        if row["dir"] == "<":
            assert got == row["line"].encode(), f"row {row['n']}"
        elif row["expect"] == "drop":
            assert got == b"", f"row {row['n']}: a dropped frame got a reply"
        else:
            assert got, f"row {row['n']}: no reply"
