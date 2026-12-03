"""Run the real gateway and MCP server over scripted Pico pins, without opening a device."""

import json
import os
import sys
from collections.abc import AsyncGenerator, Generator, Mapping
from contextlib import ExitStack, asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

from mcp import Client

from firmware.pico._types import Board
from firmware.pico.bench import BenchLED
from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    LAMP_PIN,
    LIGHT_PIN,
    OLED_ENABLE_PIN,
    POT_PIN,
    SOIL_PIN,
    STOP_SENSE_PIN,
    EnviroPlus,
    NoticeOLED,
    PicoBricksRead,
    PicoBricksSensors,
)
from firmware.pico.deploy import manifest_for
from firmware.pico.keypad import KEYPAD_ENABLE_PIN, KeypadStatus
from firmware.pico.limits import ACTUATION, MINUTE_MS
from firmware.pico.main import BUTTON_DEBOUNCE_MS
from neuromast.contract.canonical import Json, digest
from neuromast.contract.messages import Error
from neuromast.data import read_json
from neuromast.gateway import AuthorityClient, DriverHost, InProcess, Journal, SerialSession
from neuromast.gateway import Gateway as Core
from neuromast.gateway.authority import Service
from neuromast.gateway.records import errors, record_digest
from neuromast.gateway.times import parse_iso
from neuromast.mcp.server import build_server
from neuromast.owner import fixture
from neuromast.sim.plant import FW
from neuromast.sim.port import Clock, Memory
from neuromast.wiring import Local, Opened
from tests.firmware.fakes import (
    FRAMEBUF,
    KeypadMachine,
    Machine,
    NoticeMachine,
    Panel,
    PicoPort,
    Pin,
    SensorMachine,
    module,
)

AGENT = "agent:claude-code-1"
ROUTE = "route:claude-code"
EPOCH = parse_iso("2026-11-22T19:00:01Z")
OPEN_MAX = 128
# The sensor profile runs with the internal pull-down, so its open probe reads low (scripted).
PULLED_OPEN_MAX = 1_000
OUTPUTS = {
    "bench-led": ("lamp", LAMP_PIN),
    "oled-notice": ("oled", OLED_ENABLE_PIN),
    "keypad-status-board": ("pads", KEYPAD_ENABLE_PIN),
}


class Display:
    """What the scripted SSD1306 shows on its top row, visible only while the gate is powered."""

    def __init__(self, panel: Panel, gate: Pin, contact: Pin) -> None:
        self.panel = panel
        self.gate = gate
        self.contact = contact

    @property
    def visible(self) -> str:
        return self.panel.text[0] if self.gate() and self.contact() else ""


class Enviro:
    """Vendor-shaped sensor responses used by the scripted pin fixture."""

    LUX = 6

    def __init__(self) -> None:
        self.light_fault = False

    def read(self) -> tuple[float, float, float, float, int, int, int]:
        return 21.5, 101_300.0, 56.0, 16_000.0, 0xB0, 0, 0

    def get_reading(self) -> tuple[float, ...]:
        if self.light_fault:
            raise OSError("scripted light sensor unplugged")
        return (0, 0, 0, 0, 0, 0, 123.25)

    def i2c(self, *, sda: int, scl: int) -> object:
        assert (sda, scl) == (4, 5)
        return self

    def bme(self, bus: object, /, *, address: int) -> "Enviro":
        assert bus is self and address == 0x77
        return self

    def ltr(self, bus: object, /) -> "Enviro":
        assert bus is self
        return self


class Lab:
    """The owner's simulated side of the run: controls, node, installation and grant."""

    def __init__(self, profile: str, home: Path) -> None:
        self.home = home
        self.profile = profile
        self.clock = Clock()
        self.keypad = KeypadMachine(self.clock) if profile == "keypad-status-board" else None
        self.sensors = SensorMachine(self.clock) if profile == "picobricks-read-sensors" else None
        self.notice = NoticeMachine(self.clock) if profile == "oled-notice" else None
        self.machine = self.keypad or self.sensors or self.notice or Machine(self.clock)
        self.wire_live = True
        self.enviro = Enviro()
        self.contact = Pin(1)
        self.display: Display | None = None
        self.manifest = manifest_for(profile)
        self.maker: dict[str, Any] = json.loads(self.manifest)
        self.thing = ""
        self.link = b""
        board = self._board()
        storage = Memory()
        acting = profile in OUTPUTS
        if acting:
            storage.save({"latched": [ACTUATION]})
            self.machine.Pin[STOP_SENSE_PIN].value(1)
        self.port = PicoPort(
            self.clock, storage, os.urandom, board=board, manifest=self.manifest, acting=acting
        )
        self.clock.ms = MINUTE_MS + 5_000
        if profile in ("picobricks-read-reduced", "picobricks-read-sensors"):
            self.machine.adcs[SOIL_PIN].raw = 24_718
        if profile == "picobricks-read-sensors":
            self.machine.adcs[LIGHT_PIN].raw = 4_000
            self.machine.adcs[POT_PIN].raw = 320

    def _board(self) -> Board:
        if self.keypad is not None:
            return KeypadStatus(self.keypad, self.clock, self.advance)
        if self.profile == "bench-led":
            return BenchLED(self.machine, self.clock)
        if self.profile == "picobricks-read-reduced":
            return PicoBricksRead(self.machine, self.clock, legacy=False, soil_open_max=OPEN_MAX)
        if self.sensors is not None:
            return PicoBricksSensors(
                self.sensors,
                self.clock,
                lambda _: None,
                soil_open_max=PULLED_OPEN_MAX,
                soil_pull_down=True,
            )
        if self.profile == "enviro-plus":
            with ExitStack() as stack:
                for name, functions in {
                    "pimoroni_i2c": {"PimoroniI2C": self.enviro.i2c},
                    "breakout_bme68x": {"BreakoutBME68X": self.enviro.bme},
                    "breakout_ltr559": {"BreakoutLTR559": self.enviro.ltr},
                }.items():
                    stack.enter_context(driver_module(name, **functions))
                return EnviroPlus(self.machine, self.clock)
        if self.notice is not None:
            with patch.dict(sys.modules, {"framebuf": FRAMEBUF}):
                board = NoticeOLED(self.notice, self.clock, lambda _: None)
            gate = self.notice.Pin[OLED_ENABLE_PIN]
            self.display = Display(self.notice.panel, gate, self.contact)
            return board
        raise ValueError(f"no scripted fixture for {self.profile}")

    def wall(self) -> int:
        return EPOCH + self.clock.ms - MINUTE_MS - 5_000

    def advance(self, ms: int) -> None:
        """Advance a hardware timer even if nobody runs the USB or gateway loops."""
        start = self.clock.ms
        for timer in self.machine.Timer.created:
            if timer.callback is not None and timer.deadline_ms <= start + ms:
                self.clock.ms = timer.deadline_ms
                timer.fire()
        self.clock.ms = start + ms

    def press(self) -> None:
        level = self.machine.Pin[BRICKS_BUTTON_PIN]
        for value in (1, 0):
            level.value(value)
            self.port.firmware.step()
            self.advance(BUTTON_DEBOUNCE_MS)
            self.port.firmware.step()

    def press_and_poll(self, core: Core) -> None:
        self.press()
        core.tick()

    def write(self, data: bytes) -> None:
        if not self.wire_live:
            raise ConnectionError("scripted USB link removed")
        self.port.write(data)

    def read(self) -> bytes:
        if not self.wire_live:
            raise ConnectionError("scripted USB link removed")
        return self.port.read()

    def open(self) -> Opened:
        """Pair the scripted node and attach an authenticated serial gateway route."""
        with ExitStack() as stack:
            service = stack.enter_context(closing(Service(self.home / "authority.db", self.wall)))
            self.port.node.open_window()
            model = self.maker["version"]["model"]
            self.thing = service.pair(self, model, FW, digest(self.manifest))
            installed = self._installation()
            assert not errors(installed, "installed-description.schema.json")
            service.put_thing(installed)
            self._grant(service, installed)
            # A simulated separate UID admits requests only to this simulated installation.
            authority = AuthorityClient(InProcess(service), gateway_uid=os.geteuid() + 1)
            self.link = authority.link_key(self.thing)
            session = SerialSession(self, self.thing, self.link)
            session.hello()
            drivers = DriverHost(self.wall, self.clock)
            drivers.attach(installed, session, simulated=True)
            journal = stack.enter_context(
                closing(Journal(self.home / "journal.db", os.urandom(32), self.wall))
            )
            core = Core(journal, drivers, authority, self.wall, monotonic=self.clock)
            core.tick()
            return core, stack.pop_all().close

    def _installation(self) -> dict[str, Any]:
        installed = fixture("nm-sim-plant.installed.json", self.thing)
        installed.update(
            title=self.maker["title"], version=self.maker["version"] | {"instance": "1"}
        )
        installed["nm:site"].update(
            installation=self.profile, fw=FW, manifest=digest(self.manifest)
        )
        installed["properties"] = {
            name: prop
            | {
                "forms": [{"href": name, "op": ["readproperty", "observeproperty"]}],
                "nm:site": {"subject": "bench"},
            }
            for name, prop in self.maker["properties"].items()
        }
        actions: dict[str, Any] = {}
        for name, action in self.maker.get("actions", {}).items():
            template = "oled" if action["nm:type"] == "show" else name
            previous = installed["actions"][template]["nm:site"]
            limits = action["nm:limits"]
            actions[name] = action | {
                "forms": [{"href": name, "op": "invokeaction"}],
                "nm:site": previous
                | {
                    "on_loss": {
                        "to": action["nm:safe"],
                        "within_ms": limits["max_window_ms"] + limits["settle_ms"],
                    },
                    "stop": {
                        "local": (
                            "scripted keypad pad and series stop"
                            if name == "pads"
                            else "scripted series stop"
                        ),
                        "domain": ACTUATION,
                    },
                    **(
                        {"budget_key": previous["budget_key"].removesuffix("/oled") + "/pads"}
                        if name == "pads"
                        else {}
                    ),
                    "prereq": [],
                },
            }
        installed["actions"] = actions
        return installed

    def _grant(self, service: Service, installed: dict[str, Any]) -> None:
        service.register_route(
            {
                "id": ROUTE,
                "host": "Scripted local MCP client",
                "delivery": "poll",
                "liveness": "host_asserted",
                "quota_account": "quota:pico-samples",
                "purchase_isolated": True,
            }
        )
        grant = fixture("grant.json", self.thing)
        grant.update(subjects=["bench"], purpose="Scripted Pico sample", scopes=["observe"])
        grant["attention"].update(inputs=[], wakes_per_hour=1, wakes_per_day=1, reserved_per_day=0)
        grant["effects"] = []
        if self.profile == "picobricks-read-reduced":
            grant["scopes"].append("watch")
            grant["attention"].update(
                inputs=[f"{self.thing}/soil_raw"], min_hold_ms=0, min_cooldown_ms=0
            )
        if self.profile in OUTPUTS:
            grant["scopes"] += ["act", "stop"]
            name, _ = OUTPUTS[self.profile]
            source = fixture("grant.json", self.thing)["effects"][0]
            target = f"{self.thing}/{name}"
            grant["effects"] = [
                source
                | {
                    "target": target,
                    "budget_key": installed["actions"][name]["nm:site"]["budget_key"],
                }
            ]
        grant["digest"] = record_digest(grant)
        service.put_grant(grant)
        if grant["effects"]:
            approved = read_json("vectors/fixtures/records/approval-window.json")
            service.put_approval(
                approved
                | {
                    "target": grant["effects"][0]["target"],
                    "subject_digest": grant["digest"],
                    "worst_case": "Scripted direct requests on a simulated output",
                }
            )

    def dry_check(self, core: Core, ref: str, args: Mapping[str, Json]) -> Mapping[str, Json]:
        """Ask the simulated device directly, since the MCP route also checks limits."""
        state = core.drivers.health(self.thing)
        assert state is not None
        reply = core.drivers.call(
            self.thing,
            "write",
            {
                "ref": ref,
                "args": dict(args),
                "cmd": "bench-dry",
                "dry": True,
                "rev": core.drivers.links[self.thing].rev,
            },
        )
        assert isinstance(reply, Error) and reply.refusal is not None
        return reply.refusal.data


@contextmanager
def driver_module(name: str, **functions: object) -> Generator[None]:
    """Install a vendor-shaped stub only while the simulated board is constructed."""
    with patch.dict(sys.modules, {name: module(name, **functions)}):
        yield


@contextmanager
def open_lab(profile: str, home: Path) -> Generator[tuple[Lab, Local]]:
    lab = Lab(profile, home)
    with closing(Local(lab.open, {}, lab.wall, monotonic=lab.clock)) as local:
        yield lab, local


@asynccontextmanager
async def connect(profile: str, home: Path) -> AsyncGenerator[tuple[Lab, Local, Client]]:
    with open_lab(profile, home) as (lab, local):
        async with agent(local) as client:
            yield lab, local, client


def agent(local: Local) -> Client:
    """An in-process MCP transport with the real server's tool schemas and handlers."""
    return Client(build_server(local, AGENT))


async def call(client: Client, tool: str, args: dict[str, Json]) -> dict[str, Any]:
    reply = await client.call_tool(tool, args)
    assert reply.structured_content is not None
    return reply.structured_content


async def request(
    client: Client, target: str, cmd: str, args: Mapping[str, Json]
) -> dict[str, Any]:
    thing, _, _ = target.rpartition("/")
    card = await call(client, "nm_describe", {"what": "thing", "id": thing})
    state = card["thing_state"]
    return await call(
        client,
        "nm_request",
        {
            "action": "request",
            "target": target,
            "cmd": cmd,
            "args": dict(args),
            "expect_boot": state["boot"],
            "expect_rev": state["rev"],
            "expires_ms": 5_000,
        },
    )


async def adjudicate(client: Client, cmd: str, state: str) -> None:
    reply = await call(client, "nm_observe", {"mode": "command", "cmd": cmd})
    assert reply["command"]["state"] == state, reply
    assert reply["command"]["basis"] == "reported", reply


def age(fact: Mapping[str, Any], lab: Lab) -> str:
    observed = lab.wall() - parse_iso(fact["observed"])
    assert 0 <= observed <= 4_000
    return "<age> ms"
