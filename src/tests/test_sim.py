"""nm-sim's fixtures: a soil count or an unplugged probe, a lost reply and the boot clock."""

import os
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.canonical import Json, digest
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.messages import Error, Notification, Request, Result, decode, encode
from neuromast.contract.ticks import TICK_MOD
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import SerialSession
from neuromast.gateway.times import system_clock
from neuromast.sim import cli
from neuromast.sim.plant import FW, MANIFEST, Plant, soil_count
from neuromast.sim.port import SimPort
from neuromast.wiring import SimPipe

from .gateway.rig import READER, Rig
from .support import THING


def test_a_soil_count_is_a_raw_count_or_open() -> None:
    assert (soil_count("28000"), soil_count("open"), soil_count("0")) == (28000, 0, 0)
    for wrong in ("65536", "-1", "dry"):
        with pytest.raises(ValueError):
            soil_count(wrong)


def test_a_raw_zero_is_an_open_circuit_as_in_the_firmware() -> None:
    plant = Plant()
    for raw in (0, None):
        plant.soil = raw
        assert plant.read("soil_raw") == (None, "open_circuit")
    plant.soil = 28000
    assert plant.read("soil_raw") == (28000, None)


def test_nm_sim_sets_the_soil_the_lost_replies_and_the_clock() -> None:
    args = cli.parser().parse_args(["--soil", "open", "--lose-reply", "--tick", "60000"])
    port = cli.port(args)
    assert port.plant.read("soil_raw") == (None, "open_circuit")
    assert (port.lose_reply, port.clock()) >= (1, 60000)
    defaults = cli.port(cli.parser().parse_args(["--lose-reply", "2", "--soil", "28000"]))
    assert (defaults.lose_reply, defaults.plant.soil) == (2, 28000)
    assert cli.port(cli.parser().parse_args([])).lose_reply == 0
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["--lose-reply", "-1"])


def test_nm_sim_rejects_starting_ticks_outside_the_wire_range() -> None:
    parser = cli.parser()
    assert parser.parse_args(["--tick", str(TICK_MOD - 1)]).tick == TICK_MOD - 1
    for tick in (-1, TICK_MOD):
        with pytest.raises(SystemExit):
            parser.parse_args(["--tick", str(tick)])


def test_starting_at_the_maximum_tick_does_not_restore_boot_inhibit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    moments = iter((1000.0, 1000.01))
    monkeypatch.setattr("neuromast.sim.port.time.monotonic", lambda: next(moments, 1000.02))
    port = cli.port(cli.parser().parse_args(["--tick", str(TICK_MOD - 1), "--window"]))
    assert _sim_health(port)["inhibited"] == []


def _sim_health(port: SimPort) -> Mapping[str, Json]:
    service = Service(":memory:", lambda: 0)
    try:
        thing = service.pair(port, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
        link = bytes.fromhex(service.handle({"op": "link_key", "thing": thing})["link"])
    finally:
        service.close()
    session = SerialSession(port, thing, link)
    session.hello()
    reply = session.call("health", {})
    assert isinstance(reply, Result)
    return reply.result


@pytest.mark.parametrize("split_write", [True, False])
def test_loss_targets_the_write_reply_across_chunk_boundaries(
    tmp_path: Path, split_write: bool
) -> None:
    rig = Rig(tmp_path)
    assert rig.session.keys is not None
    rig.port.lose_reply = 2
    requests = [
        Request(101, "read", {"refs": ["soil_raw"]}),
        Request(
            102,
            "write",
            {"ref": "lamp", "cmd": "dry", "args": {"for_ms": 100}, "rev": 0, "dry": True},
        ),
        Request(103, "health", {}),
        Request(104, "health", {}),
    ]
    frames = [
        encode_frame(rig.session.keys.g2d, counter, encode(request))
        for counter, request in enumerate(requests, rig.session.sent + 1)
    ]
    if split_write:
        cut = frames[1].index(b'"write"') + 3
        rig.port.write(frames[0] + frames[1][:cut])
        rig.port.write(frames[1][cut:] + b"".join(frames[2:]))
    else:
        rig.port.write(b"".join(frames))
    messages = [decode(parse_frame(line).body) for line in rig.port.read().splitlines()]
    assert [m.id for m in messages if isinstance(m, Result | Error)] == [101, 104]


@pytest.mark.parametrize("with_notice", [False, True])
def test_sim_pipe_keeps_notices_and_ignores_an_interrupted_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_notice: bool
) -> None:
    read = encode_frame(None, 0, encode(Result(1, {})))
    stop = encode_frame(None, 0, encode(Result(2, {})))
    health = encode_frame(None, 0, encode(Result(3, {})))
    notice = encode_frame(None, 0, encode(Notification("event", {}))) if with_notice else b""
    script = f"""
import sys
source, sink = sys.stdin.buffer, sys.stdout.buffer
source.readline()
source.readline()
sink.write({notice!r})
sink.flush()
sink.write({stop!r})
sink.flush()
source.readline()
sink.write({read!r} + {health!r})
sink.flush()
source.read()
"""
    child = subprocess.Popen(
        [sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )

    def launched(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        return child

    assert child.stdout is not None
    stdout = child.stdout.fileno()
    read_pipe = os.read

    def short_read(fd: int, count: int) -> bytes:
        return read_pipe(fd, min(count, 13) if fd == stdout else count)

    monkeypatch.setattr("neuromast.wiring.subprocess.Popen", launched)
    monkeypatch.setattr("neuromast.wiring.os.read", short_read)
    interrupted = False
    pipe = SimPipe(tmp_path / "sim.json", reply_s=2, interrupt=lambda: interrupted)
    try:
        pipe.write(encode_frame(None, 0, encode(Request(1, "read", {}))))
        interrupted = True
        assert pipe.read() == b""
        interrupted = False
        pipe.write(encode_frame(None, 0, encode(Request(2, "stop", {}))))
        started = time.monotonic()
        assert pipe.read() == notice + stop
        assert time.monotonic() - started < 1
        pipe.write(encode_frame(None, 0, encode(Request(3, "health", {}))))
        assert pipe.read() == health
    finally:
        pipe.close()


def test_a_lost_write_reply_is_settled_by_reading_the_cmd(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.port.lose_reply = 1
    result = rig.pulse("c8")
    assert (result["state"], result["basis"]) == ("running", "reported")
    assert rig.port.plant.outputs["lamp"] is not None  # the node acted; only its reply was lost
    rig.advance(500)
    rig.drivers.health(THING)  # the lost reply carried the node's new rev
    again = rig.pulse("c9")
    assert (again["state"], again["basis"]) == ("running", "reported")  # the loss was once


def test_losing_the_read_back_too_leaves_the_pulse_unknown_until_the_node_reports(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    rig.port.lose_reply = 2
    unknown = rig.pulse("c8")
    assert unknown["state"] == "unknown" and "basis" not in unknown
    rig.advance(500)
    rig.gateway.tick()
    done: Any = rig.gateway.observe(READER, {"mode": "command", "cmd": "c8"})
    assert (done["command"]["state"], done["command"]["basis"]) == ("completed", "reported")


def test_a_reply_lost_on_the_pipe_costs_one_wait_and_nothing_after(tmp_path: Path) -> None:
    service = Service(tmp_path / "authority.db", system_clock)
    pairing = SimPipe(tmp_path / "sim.json", window=True)
    try:
        thing = service.pair(pairing, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
    finally:
        pairing.close()
    link = bytes.fromhex(service.handle({"op": "link_key", "thing": thing})["link"])
    service.close()
    pipe = SimPipe(tmp_path / "sim.json", reply_s=2.0, fixtures=["--lose-reply", "--soil", "open"])
    try:
        session = SerialSession(pipe, thing, link)
        session.hello()
        dry = {"ref": "lamp", "args": {"for_ms": 100}, "cmd": "d1", "rev": 0, "dry": True}
        assert session.call("write", dry) is None
        started = time.monotonic()
        read = session.call("read", {"refs": ["soil_raw"]})
        assert time.monotonic() - started < 1.0  # nothing is owed for the lost reply
    finally:
        pipe.close()
    assert isinstance(read, Result)
    assert read.result["unknown"] == [{"n": "soil_raw", "why": "open_circuit"}]
