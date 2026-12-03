"""A stop goes ahead of queued work and does not wait for a vendor exchange (ADS-2)."""

import os
import threading
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from neuromast.adapters import p1s
from neuromast.adapters.config import Obj, decode, encode
from neuromast.adapters.instrument import Journal, NotSent
from neuromast.adapters.p1s import PahoMqtt, PrinterAdapter
from neuromast.adapters.stdio import Requests, serve

from .test_p1s import FakeMqtt, commissioned
from .test_pulse_settle import Broker


class SlowRead(FakeMqtt):
    """The first status read never finishes on its own: it ends only by giving way to a stop."""

    def __init__(self, give_way: threading.Event) -> None:
        super().__init__()
        self.give_way = give_way
        self.entered = threading.Event()
        self.gave_way = False
        self.first = True

    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        if "pushing" in payload and self.first:
            self.first = False
            self.entered.set()
            self.gave_way = self.give_way.wait(timeout=10)
            if self.gave_way:
                raise NotSent("a stop is pending")
        return super().exchange(payload, accepts, before_publish)


def test_a_stop_overtakes_queued_work_and_an_exchange_in_progress() -> None:
    install, requests = commissioned(), Requests()
    fake = SlowRead(requests.stop_pending)
    rx, to_adapter = os.pipe()
    from_adapter, tx = os.pipe()

    def run() -> None:
        journal = Journal(":memory:")  # SQLite is opened and used on the worker thread only.
        try:
            with os.fdopen(tx, "wb") as out:
                serve(PrinterAdapter(install, fake, journal), requests, rx, out)
        finally:
            journal.db.close()

    worker = threading.Thread(target=run)
    worker.start()
    replies = os.fdopen(from_adapter, "rb")

    def send(ident: int, method: str, params: Obj) -> None:
        request = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
        os.write(to_adapter, encode(request) + b"\n")

    try:
        send(1, "hello", {"v": "nm05", "thing": install.config.thing, "rx": 65536})
        assert decode(replies.readline())["id"] == 1
        send(2, "read", {"refs": ["nozzle_temp"]})
        assert fake.entered.wait(timeout=10)
        send(3, "read", {"refs": ["bed_temp"]})  # Queued behind the read in progress.
        send(4, "stop", {"scope": "all", "cmd": "s1"})
        first, second, third = (decode(replies.readline()) for _ in range(3))
    finally:
        os.close(to_adapter)
        worker.join(timeout=10)
        replies.close()
    assert fake.gave_way
    assert first["id"] == 2 and first["result"]["unknown"] == [
        {"n": "nozzle_temp", "why": "no_response"}
    ]
    assert second["id"] == 4 and second["result"]["latched"]
    assert third["id"] == 3 and third["result"]["pack"][0]["n"] == "bed_temp"
    # The printer saw the stop first; the read that gave way published nothing.
    assert [next(iter(m.values()))["command"] for m in fake.sent] == ["stop", "ledctrl", "pushall"]
    assert not worker.is_alive()


@pytest.mark.parametrize("published", [False, True])
def test_the_mqtt_exchange_gives_way_to_a_pending_stop(
    monkeypatch: pytest.MonkeyPatch, published: bool
) -> None:
    give_way = threading.Event()

    class Stopped(Broker):
        def loop(self, *, timeout: float) -> int:
            if self.published:
                give_way.set()  # The stop arrives while the reply is awaited.
            return super().loop(timeout=timeout) if not self.connected else 0

    paho = SimpleNamespace(
        Client=Stopped, CallbackAPIVersion=SimpleNamespace(VERSION2=2), MQTTv311=4
    )

    def import_module(_name: str) -> SimpleNamespace:
        return paho

    monkeypatch.setattr(p1s, "import_module", import_module)
    monkeypatch.setattr(Broker, "fail", None)
    monkeypatch.setattr(Broker, "published", [])
    if not published:
        give_way.set()
    client = PahoMqtt("192.168.2.10", "FAKE", b"test", "", give_way)
    with pytest.raises(OSError) as interrupted:
        client.exchange({"system": {"command": "ledctrl"}}, lambda _: False, lambda: None)
    assert isinstance(interrupted.value, NotSent) != published
    assert len(Broker.published) == published
