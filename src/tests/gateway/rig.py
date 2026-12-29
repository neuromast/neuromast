"""A gateway, its authority service and nm-sim on clocks a test moves by hand. Simulated only."""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from neuromast.contract.canonical import wire_json
from neuromast.contract.frame import encode_frame
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, Launch, Link, Port, SerialSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import parse_iso
from neuromast.sim.port import Clock, Memory, SimPort

from ..support import SECRET, THING, VECTORS

FIXTURES = VECTORS / "fixtures"
RECORDS = FIXTURES / "records"
AGENT = "agent:claude-code-1"
READER = "agent:second-host-1"
LAMP = f"{THING}/lamp"
SOIL = f"{THING}/soil_raw"
BUTTON = f"{THING}/button"


def record(name: str) -> dict[str, Any]:
    """One fixture record from neuromast/data/vectors/fixtures/records."""
    return json.loads((RECORDS / name).read_text())


def installed() -> dict[str, Any]:
    """The installed description of nm-sim-plant."""
    return json.loads((FIXTURES / "nm-sim-plant.installed.json").read_text())


def fresh_index(plan: Launch, expires: str = "2099-01-01T00:00:00Z") -> dict[str, Any]:
    """A driver catalogue index, fetched recently enough, that lists the plan's entry."""
    return {"expires": expires, "drivers": {plan.driver: "active"}}


def regrant(grant: dict[str, Any], **attention: Any) -> dict[str, Any]:
    """A grant with attention members changed and its digest recomputed."""
    changed = grant | {"attention": grant["attention"] | attention}
    return changed | {"digest": record_digest(changed)}


class Wall:
    """The gateway's clock: epoch milliseconds, set by hand."""

    def __init__(self, ms: int) -> None:
        self.ms = ms

    def __call__(self) -> int:
        return self.ms


class Rig:
    """nm-sim paired with the public test secret, the fixture grants and the window approval."""

    open: ClassVar[list["Rig"]] = []

    def __init__(self, tmp: Path, at: str = "2026-11-22T19:00:01Z", own_account: bool = True):
        self.wall = Wall(parse_iso(at))
        self.node_clock = Clock(100000)
        self.port = SimPort(self.node_clock, Memory())
        self.port.node.open_window()
        pair = {"v": "nm05", "thing": THING, "s": SECRET.hex()}
        body = wire_json({"jsonrpc": "2.0", "id": 1, "method": "pair", "params": pair})
        self.port.write(encode_frame(None, 0, body.encode()))
        assert b'"proof"' in self.port.read()
        self.service = Service(
            tmp / "authority.db", self.wall, rand=os.urandom, monotonic=self.wall
        )
        self.service.put_secret(SECRET)
        self.service.put_thing(installed())
        self.service.register_route(record("describe-routes.json")["routes"][0])
        self.service.put_grant(record("grant.json"))
        self.service.put_grant(record("grant-reader.json"))
        self.service.put_approval(record("approval-window.json"))
        uid = os.getuid() + 1 if own_account else os.getuid()
        self.authority = AuthorityClient(InProcess(self.service), gateway_uid=uid)
        self.drivers = DriverHost(self.wall, monotonic=self.wall)
        self.cable = Dropping(self.port)
        self.session = SerialSession(self.cable, THING, self.authority.link_key(THING))
        self.session.hello()
        self.link: Link = self.drivers.attach(installed(), self.session, simulated=True)
        self.journal = Journal(tmp / "journal.db", b"test journal key", self.wall)
        self.gateway = Gateway(self.journal, self.drivers, self.authority, self.wall)
        Rig.open.append(self)

    def close(self) -> None:
        """Close the journal and the service's records."""
        self.journal.close()
        self.service.close()

    def advance(self, ms: int) -> None:
        """Move both clocks."""
        self.wall.ms += ms
        self.node_clock.ms += ms

    def pulse(self, cmd: str, for_ms: int = 400, principal: str = AGENT) -> dict[str, Any]:
        """Ask for one lamp pulse with the thing's current boot and revision."""
        return dict(self.gateway.request(principal, self.ask(cmd, for_ms)))

    def ask(self, cmd: str, for_ms: int) -> dict[str, Any]:
        """The `nm_request` input for one lamp pulse."""
        return {
            "action": "request",
            "target": LAMP,
            "args": {"for_ms": for_ms},
            "cmd": cmd,
            "expect_boot": self.session.boot,
            "expect_rev": self.link.rev,
            "expires_ms": 5000,
        }


def rehearse(rig: Rig, rule: Mapping[str, Any]) -> str:
    """Propose if necessary and rehearse the exact acting rule over local simulator history."""
    previous = rig.journal.last("rule", rule["id"])
    if previous is None or previous.body["digest"] != record_digest(rule):
        saved = ("revision", "digest", "state", "approval", "tuned")
        proposal = {k: v for k, v in rule.items() if k not in saved}
        made = rig.gateway.routine(AGENT, {"action": "propose", "rule": proposal})
        assert made.get("digest") == record_digest(rule), made
    if not rig.journal.entries(kinds=("fact",)):
        rig.gateway.tick()
    tested: Any = rig.gateway.routine(AGENT, {"action": "test", "id": rule["id"]})
    assert tested["digest"] == record_digest(rule), tested
    report = tested["replay"]
    assert report["passed"] and report["outputs_inhibited"] and report["samples"] > 0, report
    return next(
        str(p["id"])
        for p in rig.service.pending()
        if p["kind"] == "rule" and p["subject_digest"] == tested["digest"]
    )


class Dropping:
    """A port that loses the replies to chosen methods, as a cut cable would, and counts writes."""

    def __init__(self, port: Port) -> None:
        self.port = port
        self.lose: set[str] = set()
        self.writes = 0
        self._losing = False

    def write(self, data: bytes) -> None:
        self.writes += data.count(b'"method":"write"') - data.count(b'"dry":true')
        self._losing = any(f'"method":"{m}"'.encode() in data for m in self.lose)
        self.port.write(data)

    def read(self) -> bytes:
        data = self.port.read()
        if self._losing:
            self._losing = False
            return b""
        return data
