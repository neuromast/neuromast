"""A chamber-light pulse settles or lapses, and never holds the light busy for good (ADS-1)."""

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from neuromast.adapters import p1s
from neuromast.adapters.config import Obj
from neuromast.adapters.instrument import Journal, NotSent
from neuromast.adapters.p1s import PahoMqtt, PrinterAdapter
from neuromast.adapters.stdio import Refusal

from .test_p1s import FakeMqtt, commissioned

LIGHT = "chamber_light"


class Clock:
    def __init__(self, now: int) -> None:
        self.now = now  # Simulated milliseconds since adapter boot.

    def __call__(self) -> int:
        return self.now


class Unsent(FakeMqtt):
    """A link that fails before anything is published: connect or subscribe fails."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        if self.down:
            raise NotSent("printer connection refused")
        return super().exchange(payload, accepts, before_publish)


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[Journal]:
    journal = Journal(tmp_path / "journal.sqlite3")
    yield journal
    journal.db.close()


def pulse(adapter: PrinterAdapter, cmd: str, for_ms: int = 100) -> Obj | None:
    adm = adapter.dispatch("challenge", {"ref": LIGHT, "cmd": cmd, "ttl_ms": 2000})
    assert adm
    write = {"ref": LIGHT, "cmd": cmd, "args": {"for_ms": for_ms}, "rev": adm["rev"]}
    return adapter.dispatch("write", write | {"adm": {"nonce": adm["nonce"], "end": adm["end"]}})


def light(fake: FakeMqtt, mode: str) -> None:
    fake.status["lights_report"] = [{"node": LIGHT, "mode": mode}]


def busy(adapter: PrinterAdapter, cmd: str) -> Obj:
    with pytest.raises(Refusal, match="busy") as refused:
        pulse(adapter, cmd)
    return refused.value.data


def test_an_unseen_flash_settles_once_its_window_has_passed(journal: Journal) -> None:
    fake, clock = FakeMqtt(), Clock(1000)
    adapter = PrinterAdapter(commissioned(), fake, journal, clock=clock)
    assert (pulse(adapter, "p1") or {})["state"] == "accepted"
    light(fake, "off")  # The 100 ms flash was over before the first status read.
    assert adapter.read({"cmd": "p1"})["state"] == "accepted"
    # apply_ms 20 + for_ms 100 + settle_ms 1: the refusal says when the window ends.
    assert busy(adapter, "p2")["retry_after_ms"] == 121
    clock.now = 1121
    light(fake, "on")  # Not off at the window's end: it stays open and busy.
    assert adapter.read({"cmd": "p1"})["state"] == "accepted"
    assert busy(adapter, "p2")["retry_after_ms"] == 1000
    light(fake, "off")
    settled = adapter.read({"cmd": "p1"})
    assert (settled["state"], settled["basis"]) == ("completed", "reported")
    assert adapter.notifications[-1]["params"]["rb"] == [{"n": "light_state", "vs": "off"}]
    assert (pulse(adapter, "p2") or {})["state"] == "accepted"
    assert sum("system" in m for m in fake.sent) == 2


def test_a_flash_ending_before_the_window_settles_on_the_next_write(journal: Journal) -> None:
    fake, clock = FakeMqtt(), Clock(1000)
    adapter = PrinterAdapter(commissioned(), fake, journal, clock=clock)
    assert pulse(adapter, "p1")
    light(fake, "off")
    clock.now = 2000
    assert (pulse(adapter, "p2") or {})["state"] == "accepted"
    assert adapter.read({"cmd": "p1"})["basis"] == "reported"


def test_a_lost_pulse_stays_unknown_and_charged_for_one_full_period(journal: Journal) -> None:
    fake, clock, install = FakeMqtt(), Clock(60000), commissioned()
    install.actions[LIGHT]["nm:limits"]["on_ms_per_min"] = 400
    adapter = PrinterAdapter(install, fake, journal, clock=clock)
    fake.offline = True  # The reply is lost; the request may have left.
    assert pulse(adapter, "lost", 200) is None
    fake.offline = False
    assert adapter.read({"cmd": "lost"})["state"] == "unknown"
    assert adapter.health()["left"] == {LIGHT: {"on_ms_per_min": 200}}
    clock.now = 70000
    assert busy(adapter, "next")["retry_after_ms"] == 50000
    clock.now = 120000
    assert (pulse(adapter, "next", 200) or {})["state"] == "accepted"
    assert adapter.read({"cmd": "lost"})["state"] == "unknown"  # Recorded, never resent.
    assert sum("system" in m for m in fake.sent) == 1


def test_a_failure_before_publishing_is_a_refusal_before_any_effect(journal: Journal) -> None:
    fake, clock, install = Unsent(), Clock(60000), commissioned()
    install.actions[LIGHT]["nm:limits"]["on_ms_per_min"] = 400
    adapter = PrinterAdapter(install, fake, journal, clock=clock)
    fake.down = True
    with pytest.raises(Refusal) as refused:
        pulse(adapter, "p1", 200)
    assert refused.value.data == {
        "reason": "unavailable",
        "field": "link",
        "enforcer": "adapter",
        "retry": "later",
        "retry_after_ms": 1000,
    }
    assert adapter.health()["left"] == {LIGHT: {"on_ms_per_min": 400}}
    fake.down = False
    assert (pulse(adapter, "p1", 200) or {})["state"] == "accepted"


def test_a_pulse_from_an_earlier_boot_holds_the_light_one_period(
    tmp_path: Path, journal: Journal
) -> None:
    fake, clock = FakeMqtt(), Clock(1000)
    assert pulse(PrinterAdapter(commissioned(), fake, journal, clock=clock), "old")
    journal.db.close()
    journal = Journal(tmp_path / "journal.sqlite3")
    try:
        clock.now = 0
        adapter = PrinterAdapter(commissioned(), fake, journal, clock=clock)
        light(fake, "off")
        assert busy(adapter, "new")["retry_after_ms"] == 60000
        clock.now = 60000
        assert (pulse(adapter, "new") or {})["state"] == "accepted"
        assert adapter.read({"cmd": "old"})["state"] == "unknown"
    finally:
        journal.db.close()


class Broker:
    """A paho client double: `fail` names the step that breaks, or `None` for none."""

    fail: ClassVar[str | None] = None
    published: ClassVar[list[bytes]] = []

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        self.connected = False

    def username_pw_set(self, *_args: object) -> None: ...
    def tls_set_context(self, *_args: object) -> None: ...
    def disconnect(self) -> None: ...

    def connect(self, *_args: object, **_kwargs: object) -> None:
        if self.fail == "connect":
            raise ConnectionRefusedError("printer refused the connection")

    def subscribe(self, _topic: str) -> tuple[int, int]:
        return (1 if self.fail == "subscribe" else 0, 1)

    def loop(self, *, timeout: float) -> int:
        if not self.connected:
            self.connected = True
            ok = SimpleNamespace(is_failure=False)
            self.on_connect(self, None, None, ok, None)
            self.on_subscribe(self, None, 1, [ok], None)
            return 0
        return 7  # The link drops after the request was published.

    def publish(self, _topic: str, payload: bytes, **_kwargs: object) -> SimpleNamespace:
        self.published.append(payload)
        return SimpleNamespace(rc=0)

    on_connect: Callable[..., None]
    on_subscribe: Callable[..., None]
    on_message: Callable[..., None]


@pytest.mark.parametrize("fail", ["connect", "subscribe", None])
def test_the_mqtt_link_says_whether_anything_was_published(
    monkeypatch: pytest.MonkeyPatch, fail: str | None
) -> None:
    paho = SimpleNamespace(
        Client=Broker, CallbackAPIVersion=SimpleNamespace(VERSION2=2), MQTTv311=4
    )

    def import_module(_name: str) -> SimpleNamespace:
        return paho

    monkeypatch.setattr(p1s, "import_module", import_module)
    monkeypatch.setattr(Broker, "fail", fail)
    monkeypatch.setattr(Broker, "published", [])
    client = PahoMqtt("192.168.2.10", "FAKE", b"test", "")
    with pytest.raises(OSError) as lost:
        client.exchange({"system": {"command": "ledctrl"}}, lambda _: True, lambda: None)
    assert isinstance(lost.value, NotSent) == (fail is not None) == (not Broker.published)
