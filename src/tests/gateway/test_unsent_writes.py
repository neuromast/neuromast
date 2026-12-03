"""EXD-1: a write that provably never left is a refusal, not unknown, and fences nothing.

A failure that may have come after the write left stays unknown and fenced (DC-26). Simulated only.
"""

import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from neuromast.gateway.admission import UnixSocket
from neuromast.gateway.local_socket import NotSent, interrupt_waits, wait_interrupted
from neuromast.gateway.records import errors

from .rig import AGENT, LAMP, Rig
from .test_workers import spectro


def refused_unsent(rig: Rig, result: Mapping[str, Any], cmd: str) -> None:
    """A full refusal naming the authority, its reservation released, and nothing written."""
    assert "state" not in result
    refused = result["refused"]
    reason = (refused["reason"], refused["retry"], refused["field"])
    assert reason == ("fault", "later", "authority")
    assert refused["enforcer"] and refused["retry_after_ms"] > 0
    assert errors(refused, "refusal.schema.json") == []
    receipt = rig.journal.last("receipt", cmd)
    assert receipt is not None and receipt.body["reservation"]["state"] == "released"
    assert rig.cable.writes == 0


@pytest.mark.parametrize("step", ["begin", "sign"])
@pytest.mark.parametrize("error", [InterruptedError, TimeoutError, NotSent])
def test_an_authority_failure_before_the_write_left_is_a_refusal_and_fences_nothing(
    tmp_path: Path, step: str, error: type[OSError]
) -> None:
    rig = Rig(tmp_path)
    original = getattr(rig.authority, step)

    def failing(*args: Any) -> Any:
        raise error("authority call failed")

    setattr(rig.authority, step, failing)
    refused_unsent(rig, rig.pulse("c1"), "c1")
    setattr(rig.authority, step, original)
    rig.advance(1000)
    assert rig.pulse("c2")["state"] == "running"
    assert rig.cable.writes == 1


def test_a_failure_after_the_write_left_stays_unknown_and_fenced(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    call = rig.drivers.call

    def sent_then_failed(thing: str, method: str, params: Any) -> Any:
        reply = call(thing, method, params)
        if method == "write":
            raise InterruptedError("interrupted after the write left")
        return reply

    rig.drivers.call = sent_then_failed  # type: ignore[method-assign]
    rig.cable.lose = {"write", "read"}  # and the read by cmd cannot settle it either
    lost = rig.pulse("c1")
    assert lost["state"] == "unknown" and rig.cable.writes == 1
    receipt = rig.journal.last("receipt", "c1")
    assert receipt is not None and receipt.body["reservation"]["state"] == "held"
    rig.cable.lose = {"read"}
    again: Any = rig.pulse("c2")
    assert (again["refused"]["reason"], again["refused"]["retry"]) == ("fenced", "after_reconcile")
    assert rig.cable.writes == 1


class Preemptible:
    """The in-process transport, interrupted before sending as `UnixSocket.call` is."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def call(self, message: Mapping[str, object]) -> dict[str, Any]:
        if wait_interrupted():
            raise NotSent("adapter RPC interrupted before sending")
        return self.inner.call(message)


def test_a_stop_during_signing_still_stops_and_the_output_works_after_the_local_reset(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    rig.authority.transport = Preemptible(rig.authority.transport)
    stop_waiting = {"now": False}
    original = rig.authority.sign

    def sign(cmd: str, result: Any) -> Any:
        stop_waiting["now"] = True  # the agent's stop arrives while the write is being signed
        return original(cmd, result)

    rig.authority.sign = sign  # type: ignore[method-assign]
    with interrupt_waits(lambda: stop_waiting["now"]):
        pulse = rig.pulse("c1")
    refused_unsent(rig, pulse, "c1")
    rig.authority.sign = original  # type: ignore[method-assign]
    stop: Any = rig.gateway.request(AGENT, {"action": "stop", "scope": LAMP, "cmd": "s1"})
    assert "refused" not in stop and rig.link.latched
    latched: Any = rig.pulse("c2")
    assert latched["refused"]["reason"] == "stop_latched"
    rig.port.node.local_stop("lamp", False)  # the owner resets the latch at the board
    rig.advance(1000)
    rig.drivers.health(rig.link.description["id"])  # the gateway reads the reset
    assert not rig.link.latched
    assert rig.pulse("c3")["state"] == "running"
    assert rig.cable.writes == 1


def test_an_adapter_request_interrupted_before_it_left_is_a_refusal(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    link, asked = spectro(rig, tmp_path)
    execute = rig.authority.adapter_execute

    def interrupted(request: Any) -> Any:
        raise NotSent("adapter RPC interrupted before sending")

    rig.authority.adapter_execute = interrupted  # type: ignore[method-assign]
    result: Any = rig.gateway.request(AGENT, asked)
    assert (result["refused"]["reason"], result["refused"]["field"]) == ("fault", "authority")
    receipt = rig.journal.last("receipt", "start-1")
    assert receipt is not None and receipt.body["reservation"]["state"] == "released"
    rig.authority.adapter_execute = execute  # type: ignore[method-assign]
    reached: Any = rig.gateway.request(AGENT, asked | {"cmd": "start-2", "expect_rev": link.rev})
    assert reached["state"] == "unknown"  # reached the adapter: not fenced by start-1


def test_an_adapter_request_interrupted_after_it_left_stays_unknown_and_fenced(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    link, asked = spectro(rig, tmp_path)

    def interrupted(request: Any) -> Any:
        raise InterruptedError("adapter RPC interrupted")  # what UnixSocket.call raises once sent

    rig.authority.adapter_execute = interrupted  # type: ignore[method-assign]
    assert rig.gateway.request(AGENT, asked)["state"] == "unknown"
    again: Any = rig.gateway.request(AGENT, asked | {"cmd": "start-2", "expect_rev": link.rev})
    assert again["refused"]["reason"] == "fenced"


def test_the_socket_says_not_sent_only_when_it_gave_up_before_connecting() -> None:
    # A short folder: macOS caps a socket path at 104 bytes, and pytest's tmp_path is longer.
    with tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory:
        client = UnixSocket(Path(directory) / "absent", 0)
        with interrupt_waits(lambda: True), pytest.raises(NotSent):
            client.call({"op": "adapter_execute"})
        with interrupt_waits(lambda: True), pytest.raises(FileNotFoundError):
            client.call({"op": "adapter_relay", "method": "stop"})  # a stop is never preempted
