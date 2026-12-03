"""Model stop latches, admitted deadlines and reported outcomes on the simulated node."""

from dataclasses import dataclass
from random import Random
from typing import Any, Literal

from hypothesis import given
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from neuromast.contract.args import ArgValue
from neuromast.contract.canonical import wire_json
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.tags import auth_tag
from neuromast.contract.ticks import TICK_MOD
from neuromast.sim.port import Clock, SimPort
from tests.support import AUTHORITY, THING, Gateway

Output = Literal["lamp", "glow"]
FINAL = {"completed", "cancelled"}
OUTPUTS = st.sampled_from(["lamp", "glow"])
SCOPES = st.sampled_from(["lamp", "glow", "all"])
STEPS = st.sampled_from([0, 1, 99, 100, 499, 500, 501, 1999, 2000, 60000])


@dataclass(frozen=True)
class Effect:
    cmd: str
    until: int


def _write_params(
    ref: str, args: dict[str, ArgValue], cmd: str, challenge: dict[str, Any]
) -> dict[str, Any]:
    rev = challenge["rev"]
    end, nonce = challenge["end"], challenge["nonce"]
    tag = auth_tag(AUTHORITY, THING, challenge["boot"], nonce, end, cmd, ref, rev, args)
    return {
        "ref": ref,
        "args": args,
        "cmd": cmd,
        "rev": rev,
        "adm": {"nonce": nonce, "end": end},
        "auth": tag,
    }


class ModelGateway(Gateway):
    received: int

    def drop_write_reply(self, params: dict[str, Any]) -> None:
        """Dispatch a write and handle the deliberate gap in the inbound frame counter."""
        assert self.keys is not None
        self.sent += 1
        self.ids += 1
        request = {"jsonrpc": "2.0", "id": self.ids, "method": "write", "params": params}
        self.port.lose_reply = 1
        frame = encode_frame(self.keys.g2d, self.sent, wire_json(request).encode())
        # Replies and events share a counter, so the next received message can skip one.
        self.received += 1
        assert not self.take(self.exchange(frame))
        assert self.port.lose_reply == 0


class SimulatedNode(RuleBasedStateMachine):
    """An outside observer models the two outputs from commands, time and local controls."""

    @initialize(
        at=st.sampled_from([60000, 119999, TICK_MOD - 200]),
        first=st.none() | OUTPUTS,
        lose_reply=st.booleans(),
    )
    def start(self, at: int, first: Output | None, lose_reply: bool) -> None:
        self.clock = Clock(at)
        self.gateway = ModelGateway(SimPort(self.clock, rand=Random(0).randbytes), at=at)
        self.paired = False
        self.connected = False
        self.serial = 0
        self.active: dict[str, Effect] = {}
        self.states: dict[str, str] = {}
        self.latched: set[str] = set()
        self.events_seen: set[str] = set()
        self.event_cursor = 0
        if first is not None:
            self.pair()
            self.hello()
            self.write(first, 500, lose_reply)
            assert first in self.active

    def _command_id(self, name: str) -> str:
        self.serial += 1
        return f"{name}-{self.serial}"

    @rule()
    def pair(self) -> None:
        outcome = self.gateway.pair()
        if self.paired:
            assert outcome["error"]["data"]["reason"] == "denied"
        else:
            assert outcome["result"]["thing"] == THING
            self.paired = True

    @precondition(lambda self: self.paired)
    @rule()
    def hello(self) -> None:
        self.gateway.hello()
        self.connected = True
        assert self.gateway.call("health", {})["boot"]

    @precondition(lambda self: self.connected)
    @rule()
    def read_properties(self) -> None:
        reply = self.gateway.call("read", {"refs": ["button", "soil_raw"]})
        assert reply["tick"] == self.clock.ms % TICK_MOD
        assert reply["pack"] == [{"n": "button", "vb": False}, {"n": "soil_raw", "v": 24718}]

    @precondition(lambda self: self.connected)
    @rule(ref=OUTPUTS, duration=st.integers(1, 500), lose_reply=st.booleans())
    def write(self, ref: Output, duration: int, lose_reply: bool) -> None:
        cmd = self._command_id("write")
        ttl = 600 if ref == "lamp" else duration
        args: dict[str, ArgValue] = {"for_ms": duration} if ref == "lamp" else {"on": True}
        admission = self.gateway.admit(ref, cmd, ttl)
        if ref in self.latched:
            assert admission["reason"] == "stop_latched"
            return
        assert admission["now"] == self.clock.ms % TICK_MOD
        assert admission["end"] == (self.clock.ms + ttl) % TICK_MOD
        params = _write_params(ref, args, cmd, admission)
        if lose_reply:
            self.gateway.drop_write_reply(params)
            reported = self.gateway.call("read", {"cmd": cmd})
            accepted = reported["state"] != "unknown"
        else:
            reported = self.gateway.call("write", params)
            accepted = "state" in reported
        if not accepted:
            assert reported.get("state") == "unknown" or "reason" in reported
            return
        assert reported["state"] == "running"
        if old := self.active.get(ref):
            assert ref == "glow"
            self.states[old.cmd] = "cancelled"
        self.active[ref] = Effect(cmd, self.clock.ms + duration)
        self.states[cmd] = "running"

    @precondition(lambda self: self.connected)
    @rule(scope=SCOPES)
    def stop(self, scope: str) -> None:
        result = self.gateway.call("stop", {"scope": scope, "cmd": self._command_id("stop")})
        assert result["latched"] is True
        for domain in self._domains(scope):
            self._latch(domain)

    @rule(ref=OUTPUTS, pressed=st.booleans())
    def local_stop(self, ref: str, pressed: bool) -> None:
        lines = self.gateway.port.node.local_stop(ref, pressed)
        if self.connected:
            self.gateway.take([parse_frame(line) for line in lines])
        else:
            assert not lines
        if pressed:
            self._latch(ref)
        else:
            self.latched.discard(ref)

    def _domains(self, scope: str) -> list[str]:
        return list(self.gateway.port.plant.outputs) if scope == "all" else [scope]

    def _latch(self, domain: str) -> None:
        self.latched.add(domain)
        if stopped := self.active.pop(domain, None):
            self.states[stopped.cmd] = "cancelled"

    @rule(elapsed=STEPS)
    def step(self, elapsed: int) -> None:
        self._advance(elapsed)

    @precondition(lambda self: bool(self.active))
    @rule()
    def exact_deadline(self) -> None:
        deadline = min(effect.until for effect in self.active.values())
        self._advance(deadline - self.clock.ms)

    def _advance(self, elapsed: int) -> None:
        self.clock.ms += elapsed
        for ref, effect in list(self.active.items()):
            if self.clock.ms >= effect.until:
                self.states[effect.cmd] = "completed" if ref == "lamp" else "cancelled"
                del self.active[ref]
        if self.connected:
            self.gateway.poll()
        else:
            assert not self.gateway.port.node.poll()

    @precondition(lambda self: self.connected and bool(self.states))
    @rule(data=st.data())
    def read_command(self, data: st.DataObject) -> None:
        cmd = data.draw(st.sampled_from(list(self.states)))
        state = self.gateway.call("read", {"cmd": cmd})["state"]
        # Old final records may have left the bounded node table.
        acceptable = {self.states[cmd]}
        if self.states[cmd] in FINAL:
            acceptable.add("unknown")
        assert state in acceptable

    @invariant()
    def outputs_latches_and_events_match_model(self) -> None:
        for ref, output in self.gateway.port.plant.outputs.items():
            assert (output is not None) == (ref in self.active)
        if not self.connected:
            return
        health = self.gateway.call("health", {})
        assert set(health["latched"]) == self.latched
        for event in self.gateway.events[self.event_cursor :]:
            if event["kind"] in {"command", "lease"}:
                cmd = event["cmd"]
                assert cmd not in self.events_seen
                assert self.states[cmd] in FINAL
                assert event["state"] == self.states[cmd]
                self.events_seen.add(cmd)
        self.event_cursor = len(self.gateway.events)


def test_node_state_machine() -> None:
    run_state_machine_as_test(SimulatedNode)


@given(duration=st.integers(1, 500), lateness=st.sampled_from([-1, 0, 1, 2]))
def test_pulse_must_fit_entirely_in_its_admission(duration: int, lateness: int) -> None:
    start = TICK_MOD - 60
    gateway = Gateway(SimPort(Clock(start), rand=Random(0).randbytes), at=start)
    gateway.pair()
    gateway.hello()
    challenge = gateway.admit("lamp", "deadline", duration + 50)
    gateway.port.clock.ms += 50 + lateness
    params = _write_params("lamp", {"for_ms": duration}, "deadline", challenge)
    answer = gateway.call("write", params)
    if lateness <= 0:
        assert answer["state"] == "running"
        assert answer["until"] == (gateway.port.clock.ms + duration) % TICK_MOD
        gateway.port.clock.ms += duration
        gateway.poll()
        assert gateway.call("read", {"cmd": "deadline"})["state"] == "completed"
    else:
        assert (answer["reason"], answer["field"]) == ("expired", "adm.end")
    assert gateway.port.plant.outputs["lamp"] is None
