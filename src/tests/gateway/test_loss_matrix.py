"""E4 loss matrix: a lost party turns a held output off, and a new begin is refused. Simulated only.

Each cell starts one supervised hold on nm-sim's `glow` output and loses one party. At the
installed loss deadline (`glow`'s `nm:site.on_loss.within_ms`) the node's own clock runs once and
the output must be off on the plant. The clocks then run past the device's per-minute budget, so
that budget cannot be what refuses. In the link and gateway-process cells the agent's presence is
confirmed again just before the new `begin`, so an expired presence cannot be what refuses either.
Each cell names the component that refused the new `begin` and the field it gave, read from the
journal trace.

The controlled-clock matrix uses `SerialSession` over `SimPort`. A separate test loses the
loopback child used by `serve --sim`. When a lease event is lost, the gateway reads the hold
back by `cmd` (finding E4-1). Red cell (finding H1-X2): after a gateway restart, a new `begin`
is admitted once the device's per-minute budget refills. The cell is a strict xfail.
"""

import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.driver_host import RETRY_MIN_MS, DriverHost, SerialSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Entry
from neuromast.gateway.records import record_digest
from neuromast.sim.port import SimPort
from neuromast.wiring import SimPipe, open_sim

from ..support import THING
from .rig import AGENT, LAMP, READER, Rig, installed, record

GLOW = f"{THING}/glow"
LOSS_MS = installed()["actions"]["glow"]["nm:site"]["on_loss"]["within_ms"]
"""The installed loss deadline: the output is off this long after its party is lost."""
BUDGET_REFILL_MS = 60000
"""Past the device's on_ms_per_min budget, so the budget is not what refuses the new begin."""


class Cut:
    """A cut line: nothing sent arrives, nothing the node says comes back. The node's own clock
    still acts (its `poll`), so its lease ends on the far side of the cut."""

    def __init__(self, port: SimPort) -> None:
        self.port = port

    def write(self, data: bytes) -> None:
        del data

    def read(self) -> bytes:
        self.port.node.poll()
        return b""


def hold(rig: Rig, gateway: Gateway, cmd: str) -> dict[str, Any]:
    """`nm_request` for a hold on `glow`, with the link's current boot and revision."""
    ask = rig.ask(cmd, 1) | {"target": GLOW, "args": {"on": True}}
    return dict(gateway.request(AGENT, ask))


def start(rig: Rig) -> dict[str, Any]:
    """Grant a supervised hold on `glow`, confirm presence once, and start it."""
    grant: dict[str, Any] = record("grant.json") | {"liveness": "observed"}
    action = installed()["actions"]["glow"]
    grant["effects"].append(
        {
            "target": GLOW,
            "budget_key": action["nm:site"]["budget_key"],
            "class_max": "benign",
            "holds": True,
            "max_starts_per_day": 10,
            "max_total": {"on_ms_per_day": 10000},
        }
    )
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.service.confirm_presence(AGENT, GLOW)
    return hold(rig, rig.gateway, "hold")


def lose(rig: Rig, party: str) -> Gateway:
    """Lose one party, check the output at the loss deadline, and return the gateway after."""
    if party == "link":
        rig.cable.port = Cut(rig.port)  # type: ignore[assignment]
    rig.advance(LOSS_MS)
    rig.port.node.poll()  # the node alone, on its own clock; no gateway reads what it says
    assert rig.port.plant.outputs["glow"] is None, "output still on at the installed loss deadline"
    rig.advance(BUDGET_REFILL_MS)
    if party == "gateway_process":
        gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    else:
        gateway = rig.gateway  # agent keepalive or link: the gateway is still running
    if party != "agent_keepalive":
        rig.service.confirm_presence(AGENT, GLOW)  # the agent is still here
    return gateway


REFUSAL = {
    "agent_keepalive": ("authority", "liveness"),
    "gateway_process": ("gateway", None),
    "link": ("gateway", "target"),
}
"""Who refused the new begin, and on which field. Gateway process: any gateway refusal."""
RED = "finding H1-X2: after a gateway restart nothing refuses a new begin (simulated)"
CELLS = [
    pytest.param("serial", "agent_keepalive"),
    pytest.param("serial", "gateway_process", marks=pytest.mark.xfail(strict=True, reason=RED)),
    pytest.param("serial", "link"),
]
WITNESS_CELLS = [
    pytest.param("serial", "agent_keepalive"),
    pytest.param("serial", "gateway_process"),
    pytest.param("serial", "link"),
]


def cell(tmp_path: Path, route: str, party: str) -> tuple[Gateway, dict[str, Any], list[Entry]]:
    """Run one cell: start the hold, lose the party (the output is off at the loss deadline), ask
    again; the journal trace after start."""
    assert route == "serial"
    rig = Rig(tmp_path)
    started = start(rig)
    assert started["state"] == "running"
    assert rig.port.plant.outputs["glow"] == {"on": True}
    head = rig.journal.head()
    gateway = lose(rig, party)
    gateway.tick()
    again = hold(rig, gateway, "again")
    if party == "link":
        assert (again["refused"]["reason"], again["refused"]["retry"]) == (
            "fenced",
            "after_reconcile",
        )
        rig.cable.port = rig.port  # the line is mended; the node's notice was lost in the cut
        gateway.tick()
    return gateway, again, rig.journal.entries(head, kinds=("command", "receipt", "outcome"))


@pytest.mark.parametrize(("route", "party"), CELLS)
def test_a_lost_party_turns_the_hold_off_and_a_new_begin_is_journalled_refused(
    tmp_path: Path, route: str, party: str
) -> None:
    _, again, trace = cell(tmp_path, route, party)
    enforcer, field = REFUSAL[party]
    assert "refused" in again, f"the new begin was not refused: {again}"
    assert again["refused"]["enforcer"] == enforcer
    if field is not None:
        assert again["refused"]["field"] == field
    refused = [e for e in trace if e.key == "again" and e.kind == "receipt"]
    assert refused and refused[-1].body["refused"] == again["refused"]
    assert not [e for e in trace if e.key == "again" and e.kind == "outcome"]


@pytest.mark.parametrize(("route", "party"), WITNESS_CELLS)
def test_the_journal_records_that_the_lost_hold_ended(
    tmp_path: Path, route: str, party: str
) -> None:
    gateway, _, trace = cell(tmp_path, route, party)
    ended = [e for e in trace if e.key == "hold" and e.kind == "outcome"]
    assert ended, f"no outcome journalled for the lost hold: {[(e.kind, e.key) for e in trace]}"
    assert ended[-1].body["outcome"]["state"] != "running"
    view = gateway.executor.command("hold")
    assert view is not None and view["state"] != "running"


@pytest.mark.parametrize("party", ["agent_keepalive", "gateway_process", "link", "node_reboot"])
def test_open_hold_is_read_back_when_the_lost_party_returns(tmp_path: Path, party: str) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    original_boot, original_keys = rig.session.boot, rig.session.keys
    gateway = lose(rig, party)
    if party == "gateway_process":
        # A new driver host opens the port and authenticates before the gateway starts.
        rig.drivers = DriverHost(rig.wall, monotonic=rig.wall)
        rig.session = SerialSession(rig.cable, THING, rig.authority.link_key(THING))
        rig.session.hello()
        rig.link = rig.drivers.attach(installed(), rig.session, simulated=True)
        gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    elif party == "link":
        gateway.tick()  # detect the lost reply
        gateway.tick()  # first reconnect fails while the line is cut
        rig.cable.port = rig.port
        gateway.tick()  # the retry is still in backoff
        assert rig.link.health == "offline" and rig.session.boot == original_boot
        rig.advance(RETRY_MIN_MS)
    elif party == "node_reboot":
        rig.port.reboot()
        gateway.tick()  # detect the old session no longer answers

    assert rig.cable.writes == 1
    gateway.tick()
    assert rig.cable.writes == 1  # recovery only read the old command
    assert rig.link.health == "ok"
    assert (rig.session.keys == original_keys) == (party == "agent_keepalive")
    assert (rig.session.boot != original_boot) == (party == "node_reboot")

    ended = rig.journal.last("outcome", "hold")
    assert ended is not None
    if party == "node_reboot":
        assert ended.body["outcome"] == {"state": "unknown"}
        assert ended.body["health"]["why"] == "new_boot"
        rig.advance(BUDGET_REFILL_MS)
        gateway.tick()
        rig.service.confirm_presence(AGENT, GLOW)
        refused = hold(rig, gateway, "after-reboot")["refused"]
        assert (refused["reason"], refused["retry"]) == ("fenced", "after_reconcile")
        assert rig.cable.writes == 1
        stopped = gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "s1"})
        assert stopped["latched"] is True
    else:
        assert ended.body["outcome"] == {"state": "cancelled", "basis": "reported"}
        assert ended.body["health"]["why"] == "no_lease"
        if party != "gateway_process":
            rig.service.confirm_presence(AGENT, GLOW)
            assert hold(rig, gateway, "after-recovery")["state"] == "running"


def test_readback_failure_after_hello_keeps_the_output_fenced(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    gateway = lose(rig, "link")
    gateway.tick()
    rig.cable.port = rig.port
    rig.cable.lose = {"read"}
    gateway.tick()
    view = gateway.executor.command("hold")
    assert view is not None and view["state"] == "unknown" and "basis" not in view
    assert hold(rig, gateway, "before-readback")["refused"]["reason"] == "fenced"
    assert rig.cable.writes == 1
    rig.cable.lose.clear()
    gateway.tick()
    view = gateway.executor.command("hold")
    assert view is not None and view["state"] == "cancelled" and view["basis"] == "reported"
    assert rig.cable.writes == 1


@pytest.mark.parametrize("initial", ["unknown", "running"])
def test_unlinked_legacy_outcome_cannot_settle_an_open_receipt_after_reboot(
    tmp_path: Path, initial: str
) -> None:
    rig = Rig(tmp_path)
    cmd = "before-reboot"
    if initial == "unknown":
        rig.cable.lose = {"write", "read"}
    assert rig.pulse(cmd)["state"] == initial
    rig.journal.append(
        "outcome",
        {"cmd": cmd, "thing": THING, "outcome": {"state": "completed", "basis": "reported"}},
        key=cmd,
    )

    original_boot = rig.session.boot
    rig.port.reboot()
    rig.advance(BUDGET_REFILL_MS)
    rig.session.reconnect()
    rig.drivers.health(THING)
    assert rig.session.boot != original_boot
    rig.cable.lose = {"read"}
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)

    view: Any = rig.gateway.observe(READER, {"mode": "command", "cmd": cmd})["command"]
    assert view["state"] == "unknown" and "basis" not in view
    refused = rig.pulse("after-reboot")["refused"]
    assert (refused["reason"], refused["retry"]) == ("fenced", "after_reconcile")
    assert rig.cable.writes == 1


@pytest.mark.parametrize("first_call", ["tick", "request", "observe", "retry", "observe-storage"])
def test_a_startup_pulse_fences_its_output_after_both_gateway_and_node_restart(
    tmp_path: Path, first_call: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    assert rig.pulse("before-reboot")["state"] == "running"
    original_boot = rig.session.boot
    rig.port.reboot()
    rig.node_clock.ms += BUDGET_REFILL_MS
    assert not rig.port.plant.outputs["lamp"]
    rig.drivers = DriverHost(rig.wall, monotonic=rig.wall)
    rig.session = SerialSession(rig.cable, THING, rig.authority.link_key(THING))
    rig.session.hello()
    rig.link = rig.drivers.attach(installed(), rig.session, simulated=True)
    assert rig.session.boot != original_boot
    append = rig.journal.append

    def fail_outcome(kind: str, body: dict[str, Any], key: str | None = None) -> Entry:
        if kind == "outcome":
            raise sqlite3.OperationalError("disk I/O error")
        return append(kind, body, key)

    with monkeypatch.context() as patch:
        if first_call == "observe-storage":
            patch.setattr(rig.journal, "append", fail_outcome)
        rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    view: Any = None
    if first_call == "tick":
        rig.gateway.tick()
        view = rig.gateway.executor.command("before-reboot")
    elif first_call in ("observe", "observe-storage"):
        head = rig.journal.head()
        result: Any = rig.gateway.observe(READER, {"mode": "command", "cmd": "before-reboot"})
        view = result["command"]
        assert result["journal_rev"] == rig.journal.head() == head
        assert view["journal_rev"] <= head
    elif first_call == "retry":
        view = rig.pulse("before-reboot")
        assert view["dup"] is True
    if first_call != "request":
        assert view is not None and view["state"] == "unknown" and "basis" not in view
    refused = rig.pulse("after-reboot").get("refused")
    assert refused is not None and refused["reason"] == "fenced"
    assert refused["retry"] == "after_reconcile" and rig.cable.writes == 1
    view = rig.gateway.executor.command("before-reboot")
    assert view is not None and view["state"] == "unknown" and "basis" not in view
    stopped = rig.gateway.request(AGENT, {"action": "stop", "scope": LAMP, "cmd": "s1"})
    assert stopped["latched"] is True


def test_the_loopback_child_restarts_and_keeps_its_stop_latch(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    made = subprocess.run(
        [sys.executable, "-m", "neuromast.owner", str(home)], capture_output=True, check=True
    )
    assert b"Paired simulated thing" in made.stderr
    gateway, close = open_sim(home)
    try:
        (thing,) = gateway.drivers.links
        link = gateway.drivers.links[thing]
        session = link.session
        assert isinstance(session, SerialSession) and isinstance(session.port, SimPipe)
        port = session.port
        boot, child = session.boot, port.process
        stop = {"action": "stop", "scope": f"{thing}/glow", "cmd": "s1"}
        assert gateway.request(AGENT, stop)["latched"] is True
        child.kill()
        child.wait(timeout=5)
        gateway.tick()  # the closed stream is detected even when the next sample is not due
        gateway.tick()
        assert port.process is not child and session.boot != boot
        assert link.health == "ok" and link.latched == ["glow"]
        assert "budget_lost" in link.inhibited
    finally:
        close()


def test_a_stop_can_reconnect_before_the_next_scheduled_retry(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    gateway = lose(rig, "link")
    gateway.tick()
    gateway.tick()
    assert rig.link.retry_at is not None and rig.link.retry_at > rig.wall.ms
    rig.cable.port = rig.port
    stopped = gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "s1"})
    assert stopped["latched"] is True and rig.link.latched == ["glow"]
    assert rig.link.retry_at is None and rig.cable.writes == 1


def test_stop_reconnect_exposes_a_previous_boot_pulse_before_tick(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    first = rig.pulse("before-reboot")
    assert first["state"] == "running" and first["basis"] == "reported"
    original_boot = rig.session.boot
    rig.port.reboot()
    rig.advance(BUDGET_REFILL_MS)

    # Stop a separate domain so the lamp retry can reach command identity (SP-34).
    # No tick runs between reboot, stop, observation, retry or the next admission attempt.
    stopped = rig.gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "s1"})
    assert stopped["latched"] is True and rig.link.latched == ["glow"]
    assert rig.link.health == "ok" and rig.session.boot != original_boot

    head, rpc_count = rig.journal.head(), rig.session.ids
    observed: Any = rig.gateway.observe(READER, {"mode": "command", "cmd": "before-reboot"})
    view = observed["command"]
    assert view["state"] == "unknown" and "basis" not in view
    assert view["receipt"] == first["receipt"]
    assert view["journal_rev"] <= observed["journal_rev"] == rig.journal.head() == head

    retry = rig.pulse("before-reboot")
    assert retry["dup"] is True and retry["receipt"] == first["receipt"]
    assert retry["state"] == "unknown" and "basis" not in retry
    assert rig.session.ids == rpc_count

    refused = rig.pulse("after-reboot")["refused"]
    assert (refused["reason"], refused["retry"]) == ("fenced", "after_reconcile")
    assert rig.cable.writes == 1


def test_a_stop_latched_on_the_cut_side_is_seen_before_routines_advance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    gateway = lose(rig, "link")
    gateway.tick()
    rig.port.node.local_stop("glow", True)  # the gateway never sees the latch event
    rig.cable.port = rig.port

    stopped: list[str] = []

    def step_routines(_grants: object) -> None:
        assert stopped == [GLOW]
        view = gateway.executor.command("hold")
        assert view is not None and view["state"] == "cancelled"

    monkeypatch.setattr(gateway, "_stop_routines", stopped.append)
    monkeypatch.setattr(gateway, "_step_routines", step_routines)
    gateway.tick()
    assert rig.link.latched == ["glow"]
