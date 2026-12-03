"""An adapter holds every limit its sheet declares, or does not start (ADS-3)."""

import pytest

from neuromast.adapters.config import Obj, decode, encode
from neuromast.adapters.instrument import Journal
from neuromast.adapters.p1s import PrinterAdapter

from .test_p1s import FakeMqtt, commissioned


@pytest.mark.parametrize("name", ["on_ms_per_hour", "pulses_per_min", "min_off_ms"])
def test_a_limit_the_adapter_does_not_hold_stops_it_starting(name: str) -> None:
    install = commissioned()
    install.actions["chamber_light"]["nm:limits"][name] = 500
    journal = Journal(":memory:")
    try:
        with pytest.raises(ValueError, match=f"chamber_light.*{name}"):
            PrinterAdapter(install, FakeMqtt(), journal)
    finally:
        journal.db.close()


def test_a_pulse_without_max_on_ms_is_bounded_by_its_window() -> None:
    fake, install = FakeMqtt(), commissioned()
    limits = install.actions["chamber_light"]["nm:limits"]
    del limits["max_on_ms"]
    limits["max_window_ms"] = 400  # The longest pulse is then 400 - settle_ms = 399 ms.
    journal = Journal(":memory:")
    adapter = PrinterAdapter(install, fake, journal)
    ident = 0

    def rpc(method: str, params: Obj) -> Obj:
        nonlocal ident
        ident += 1
        request = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
        (reply,) = adapter.exchange(encode(request) + b"\n")
        return decode(reply)

    try:
        rpc("hello", {"v": "nm05", "thing": install.config.thing, "rx": 65536})
        write: Obj = {"ref": "chamber_light", "cmd": "x1", "rev": 0, "dry": True}
        refused = rpc("write", write | {"args": {"for_ms": 400}})["error"]["data"]
        assert (refused["reason"], refused["value"], refused["bound"]) == ("out_of_range", 400, 399)
        assert rpc("write", write | {"args": {"for_ms": 399}})["result"]["dry"]
        assert not fake.sent
    finally:
        journal.db.close()
