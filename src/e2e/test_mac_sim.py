"""Simulated end-to-end observation over the framed node subprocess's pipes."""

import secrets
from contextlib import closing
from pathlib import Path

from neuromast.conformance.transport import Exchange, SimLinePort, pair_simulated
from neuromast.contract.keys import link_key
from neuromast.contract.messages import Result
from neuromast.gateway.driver_host import SerialSession
from neuromast.sim.port import FileStore, SimPort
from neuromast.wiring import SimPipe


def test_simulated_soil_reading(tmp_path: Path) -> None:
    state = tmp_path / "simulated-node.json"
    secret = secrets.token_bytes(32)
    fixture = SimPort(store=FileStore(state))
    fixture.node.open_window()
    thing = pair_simulated(Exchange(SimLinePort(fixture), serial=True), secret)

    with closing(SimPipe(state, fixtures=("--soil", "28000"))) as pipe:
        session = SerialSession(pipe, thing, link_key(secret))
        hello = session.hello()
        reply = session.call("read", {"refs": ["soil_raw"]})

    assert isinstance(reply, Result)
    assert reply.result["boot"] == hello["boot"]
    assert reply.result["pack"] == [{"n": "soil_raw", "v": 28000}]
    assert "unknown" not in reply.result
