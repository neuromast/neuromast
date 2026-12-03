"""Replay optional shelf telemetry without a socket, credentials or equipment."""

from collections.abc import Callable
from typing import cast

from neuromast.adapters.config import Obj, decode, encode
from neuromast.adapters.showcase_status import (
    SHELLY_STATUS_PATH,
    P1SStatusReplay,
    ShellyStatusReplay,
)
from neuromast.adapters.stdio import Node
from neuromast.gateway.journal import Journal
from neuromast.gateway.state import WorldState


def request(node: Node, method: str, params: Obj) -> Obj:
    [response] = node.exchange(
        encode({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + b"\n"
    )
    return decode(response)


class Fixture:
    def __init__(self) -> None:
        self.tick = 0
        self.plug: Obj = {}
        self.printer: Obj = {}
        self.loss: type[OSError] | None = None

    def get(self, path: str) -> Obj:
        assert path == SHELLY_STATUS_PATH
        if self.loss:
            raise self.loss
        return self.plug

    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        assert list(payload) == ["pushing"] and payload["pushing"]["command"] == "pushall"
        before_publish()
        if self.loss:
            raise self.loss
        report: Obj = {"print": {"command": "push_status", **self.printer}}
        assert accepts(report)
        return report


def main() -> None:
    fixture = Fixture()
    plug = ShellyStatusReplay("urn:nm:thing:0000000000000001", fixture.get, lambda: fixture.tick)
    printer = P1SStatusReplay("urn:nm:thing:0000000000000002", fixture, lambda: fixture.tick)
    epoch_ms = 1_800_000_000_000  # scripted reference time
    journal = Journal(":memory:", b"scripted replay", lambda: epoch_ms + fixture.tick)
    world = WorldState(journal, journal.clock)
    steps: tuple[tuple[str, int, Obj, Obj, type[OSError] | None], ...] = (
        ("idle", 0, {"id": 0, "output": False, "apower": 0}, {"gcode_state": "IDLE"}, None),
        (
            "running",
            5_000,
            {"id": 0, "output": True, "apower": 12.5},
            {"gcode_state": "RUNNING", "mc_percent": 19},
            None,
        ),
        ("report timed out", 21_000, {}, {}, TimeoutError),
        (
            "native faults",
            26_000,
            {"id": 0, "output": False, "apower": 0, "errors": ["overpower"]},
            {"gcode_state": "FAILED", "print_error": 42, "hms": [{"attr": 7, "code": 42}]},
            None,
        ),
        ("disconnected", 31_000, {}, {}, ConnectionError),
        (
            "recovered",
            36_000,
            {"id": 0, "output": True, "apower": 11},
            {"gcode_state": "IDLE"},
            None,
        ),
    )
    try:
        for node in (plug, printer):
            assert "result" in request(
                node, "hello", {"v": "nm05", "thing": node.install.config.thing, "rx": 65536}
            )
        for name, tick, plug_reply, printer_reply, loss in steps:
            fixture.tick, fixture.plug, fixture.printer, fixture.loss = (
                tick,
                plug_reply,
                printer_reply,
                loss,
            )
            for node in (plug, printer):
                installed = node.install.installed
                result = request(node, "read", {"refs": list(installed["properties"])})
                if "result" in result:
                    sample = cast(Obj, result["result"])
                    world.ingest(installed, sample, epoch_ms + sample["tick"], sim=True)
                faults = request(node, "health", {})["result"]["faults"]
                facts = world.snapshot(subject=installed["title"])
                print(
                    encode(
                        {
                            "evidence": "scripted replay",
                            "step": name,
                            "device": installed["title"],
                            "faults": faults,
                            "facts": facts,
                        }
                    ).decode()
                )
    finally:
        journal.close()


if __name__ == "__main__":
    main()
