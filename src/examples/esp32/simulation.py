"""Stand-ins for an ESP32-C3, connected to the real gateway over authenticated serial frames."""

import json
import os
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import anyio
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from firmware.esp32._types import Pin as BoardPin
from firmware.esp32.boards import (
    BOOT_BUTTON_PIN,
    BUTTON_PIN,
    CYBERBRICK_BUTTON_PIN,
    LAMP_PIN,
    STOP_PIN,
    LightBoard,
    RoomSensor,
    button_led,
    cyberbrick_core,
)
from firmware.esp32.deploy import build_bundle
from firmware.esp32.limits import ACTUATION, WATCHDOG_MS
from firmware.esp32.main import BUTTON_DEBOUNCE_MS, HOLD_MS, Firmware
from neuromast.contract.canonical import digest
from neuromast.data import VECTORS
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, SerialSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import parse_iso
from neuromast.mcp.server import build_server
from neuromast.node.core import Node
from neuromast.sim.port import Clock, Memory
from neuromast.wiring import Local

PRINCIPAL = "agent:claude-code-1"


class Pin:
    def __init__(self, level: int) -> None:
        self.level = level
        self.rises = 0
        self.on_rise: Callable[[object], None] | None = None
        self.pending = False
        self.read_fault = False

    def __call__(self) -> int:
        if self.read_fault:
            raise OSError("scripted GPIO read failure")
        return self.level

    def value(self, level: int, /) -> None:
        rises = level > self.level
        self.level = level
        if rises:
            self.rises += 1
            self.pending = self.on_rise is not None

    def dispatch(self) -> None:
        if self.pending and self.on_rise is not None:
            self.pending = False
            self.on_rise(self)

    def irq(self, *, handler: Callable[[object], None], trigger: int) -> None:
        assert trigger == Pins.IRQ_RISING
        self.on_rise = handler


class Pins:
    IN: int = 0
    OUT: int = 1
    PULL_UP: int = 2
    IRQ_RISING: int = 3

    def __init__(self) -> None:
        self.pins: dict[int, Pin] = {}
        self.outputs: set[int] = set()

    def __call__(self, number: int, mode: int, pull: int | None = None, *, value: int = 0) -> Pin:
        if mode == self.OUT:
            self.outputs.add(number)
        pin = Pin(int(mode == self.IN and pull == self.PULL_UP) if mode == self.IN else value)
        self.pins[number] = pin
        return pin


class Temperature:
    def __init__(self) -> None:
        self.value: float | None = 34.5

    def mcu_temperature(self) -> float:
        if self.value is None:
            raise OSError("scripted temperature failure")
        return self.value


class Pixels:
    def __init__(self) -> None:
        self.pending = self.rgb = (0, 0, 0)
        self.writes: list[tuple[int, int, int]] = []

    def NeoPixel(self, pin: BoardPin, count: int, /) -> "Pixels":
        assert pin() == 0 and count == 1
        return self

    def __setitem__(self, index: int, rgb: tuple[int, int, int], /) -> None:
        assert index == 0
        self.pending = rgb

    def write(self) -> None:
        self.rgb = self.pending
        self.writes.append(self.rgb)


class Timer:
    """An alarm becomes ready on the hardware clock. The VM may service it later."""

    ONE_SHOT: int = 0

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.deadline: int | None = None
        self.callback: Callable[[object], None] | None = None

    def __call__(self, number: int, /) -> "Timer":
        assert number == 0
        return self

    def init(
        self, *, mode: int, period: int, callback: Callable[[object], None], hard: bool
    ) -> None:
        assert mode == self.ONE_SHOT and not hard and period > 0
        self.deadline = self.clock() + period
        self.callback = callback

    def deinit(self) -> None:
        self.deadline = None
        self.callback = None

    def dispatch(self) -> None:
        if self.deadline is not None and self.clock() >= self.deadline:
            callback = self.callback
            assert callback is not None
            self.deinit()
            callback(self)


class Watchdog:
    def __init__(self, clock: Clock, timeout: int) -> None:
        self.clock = clock
        self.timeout = timeout
        self.last_feed = clock()
        self.feeds = 0

    def feed(self) -> None:
        self.last_feed = self.clock()
        self.feeds += 1

    def expired(self) -> bool:
        return self.clock() - self.last_feed >= self.timeout


class Machine:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.Pin = Pins()
        self.Timer = Timer(clock)
        self.watchdog: Watchdog | None = None

    def WDT(self, *, timeout: int) -> Watchdog:
        self.watchdog = Watchdog(self.clock, timeout)
        return self.watchdog


class Cable:
    """Binary streams for Firmware and a serial Port for the gateway."""

    def __init__(self) -> None:
        self.incoming = bytearray()
        self.outgoing = bytearray()
        self.connected = True
        self.fail_tx = False

    def ready(self) -> bool:
        return bool(self.incoming)

    def receive(self, n: int, /) -> bytes:
        data = bytes(self.incoming[:n])
        del self.incoming[:n]
        return data

    def transmit(self, data: bytes, /) -> int:
        if self.fail_tx:
            raise OSError("scripted transmit failure")
        if self.connected:
            # Exercise the firmware's handling of short stream writes.
            data = data[:32]
            self.outgoing.extend(data)
        return len(data)


class Input:
    def __init__(self, cable: Cable) -> None:
        self.read = cable.receive


class Output:
    def __init__(self, cable: Cable) -> None:
        self.write = cable.transmit


class Device:
    """The actual ESP32 loop with scripted machine, clocks and binary streams."""

    def __init__(self, profile: str, manifest: bytes, fw: str, state: Memory | None = None) -> None:
        self.profile = profile
        self.clock = Clock(100000)
        self.machine = Machine(self.clock)
        self.temperature = Temperature()
        self.pixels = Pixels()
        self.cable = Cable()
        if profile == "c3-button-led":
            self.board = button_led(self.machine, self.clock)
            self.button = BUTTON_PIN
            self.machine.Pin.pins[STOP_PIN].value(0)
        elif profile == "cyberbrick-core":
            self.board = cyberbrick_core(self.machine, self.clock, self.pixels)
            self.button = CYBERBRICK_BUTTON_PIN
        elif profile == "room-sensor":
            self.board = RoomSensor(self.machine, self.temperature)
            self.button = BOOT_BUTTON_PIN
        else:
            raise ValueError(profile)
        acting = isinstance(self.board, LightBoard)
        self.state = state if state is not None else Memory()
        if acting:
            kept = self.state.load()
            kept["latched"] = [ACTUATION]
            self.state.save(kept)
        node = Node(manifest, fw, self.board, self.clock, self.state, os.urandom)
        watchdog = self.machine.WDT(timeout=WATCHDOG_MS) if acting else None
        self.loop = Firmware(
            node,
            self.board,
            self.clock,
            Input(self.cable),
            Output(self.cable),
            self.cable.ready,
            watchdog=watchdog,
        )

    @property
    def node(self) -> Node:
        return self.loop.node

    def step(self) -> None:
        for pin in self.machine.Pin.pins.values():
            pin.dispatch()
        self.machine.Timer.dispatch()
        self.loop.step()

    def write(self, data: bytes) -> None:
        if self.cable.connected:
            self.cable.incoming.extend(data)
        while self.cable.ready():
            self.step()

    def read(self) -> bytes:
        self.step()
        payload = bytes(self.cable.outgoing)
        self.cable.outgoing.clear()
        return payload

    def advance(self, ms: int) -> None:
        end = self.clock() + ms
        if self.machine.watchdog is not None:
            # A working simulated loop services the watchdog between scenario boundaries.
            interval = WATCHDOG_MS // 2
            while self.clock() + interval < end:
                self.clock.ms += interval
                self.step()
        self.clock.ms = end
        self.step()

    def press(self, ms: int = BUTTON_DEBOUNCE_MS) -> None:
        button = self.machine.Pin.pins[self.button]
        button.value(0)
        self.step()
        self.advance(BUTTON_DEBOUNCE_MS)
        self.advance(ms)
        button.value(1)
        self.step()
        self.advance(BUTTON_DEBOUNCE_MS)

    @property
    def lit(self) -> bool:
        if self.profile == "cyberbrick-core":
            return any(self.pixels.rgb)
        return bool(self.machine.Pin.pins[LAMP_PIN]())


def fixture(name: str) -> dict[str, Any]:
    return json.loads((VECTORS / "fixtures" / "records" / name).read_bytes())


class Sample:
    """Set up a simulated owner's records and give a real MCP client one grant."""

    local: Local
    serial: SerialSession

    def __init__(self, home: Path, profile: str) -> None:
        bundle = home / "bundle"
        self.fw = build_bundle(bundle, profile)
        self.manifest = (bundle / "manifest.json").read_bytes()
        self.device = Device(profile, self.manifest, self.fw)
        self.wall = Clock(parse_iso("2026-11-22T19:00:01Z"))
        self.home = home

    def open(self) -> tuple[Gateway, Callable[[], None]]:
        service = Service(":memory:", self.wall, monotonic=self.wall)
        journal = Journal(self.home / "journal.db", os.urandom(32), self.wall)

        def close() -> None:
            journal.close()
            service.close()

        try:
            gateway = self._gateway(service, journal)
        except BaseException:
            close()
            raise
        return gateway, close

    def _gateway(self, service: Service, journal: Journal) -> Gateway:
        maker: dict[str, Any] = json.loads(self.manifest)
        self.device.press()
        model = maker["version"]["model"]
        manifest_digest = digest(self.manifest)
        self.thing = service.pair(self.device, model, self.fw, manifest_digest)
        self.target = f"{self.thing}/lamp"
        props = {
            ref: fact
            | {
                "forms": [{"href": ref, "op": ["readproperty", "observeproperty"]}],
                "nm:site": {"subject": self.device.profile},
            }
            for ref, fact in maker["properties"].items()
        }
        actions = {
            ref: action
            | {
                "forms": [{"href": ref, "op": ["invokeaction"]}],
                "nm:site": {
                    "class": "benign",
                    "direction": {"pulse": "away"},
                    "enforcer": "device",
                    "budget_key": self.target,
                    "on_loss": {"to": "off", "within_ms": action["nm:limits"]["max_on_ms"]},
                    "stop": {
                        "local": "scripted local contact",
                        "domain": ACTUATION,
                        "tested": "2026-11-22",
                    },
                    "prereq": ["stop_tested"],
                },
            }
            for ref, action in maker.get("actions", {}).items()
        }
        installed = {
            "@context": [
                "https://www.w3.org/2022/wot/td/v1.1",
                "https://neuromast.example/ns/v0.5/context.jsonld",
            ],
            "id": self.thing,
            "title": maker["title"],
            "version": maker["version"] | {"instance": "1"},
            "base": f"nm+serial://{self.device.profile}/",
            "securityDefinitions": {"paired": {"scheme": "psk"}},
            "security": ["paired"],
            "nm:site": {
                "installation": self.device.profile,
                "binding": "serial/nm05",
                "sec": "wired",
                "attest": "vouched",
                "signer": "gateway:simulated-esp32",
                "manifest": manifest_digest,
                "fw": self.fw,
            },
            "properties": props,
            "actions": actions,
        }
        service.put_thing(installed)
        service.register_route(fixture("describe-routes.json")["routes"][0])
        grant = fixture("grant.json")
        grant["subjects"] = [self.device.profile]
        grant["attention"]["inputs"] = [f"{self.thing}/{ref}" for ref in props]
        effect = grant["effects"][0] | {"target": self.target, "budget_key": self.target}
        grant["effects"] = [effect] if actions else []
        grant["scopes"] = ["observe", "act", "stop"] if actions else ["observe"]
        del grant["digest"]
        service.put_grant(grant | {"digest": record_digest(grant)})
        if actions:
            approval = fixture("approval-window.json")
            service.put_approval(
                approval | {"target": self.target, "subject_digest": record_digest(grant)}
            )
        authority = AuthorityClient(InProcess(service), gateway_uid=os.getuid() + 1)
        self.serial = SerialSession(self.device, self.thing, authority.link_key(self.thing))
        self.serial.hello()
        drivers = DriverHost(self.wall, monotonic=self.wall)
        drivers.attach(installed, self.serial, simulated=True)
        gateway = Gateway(journal, drivers, authority, self.wall, monotonic=self.wall)
        gateway.tick()
        return gateway

    async def tick(self, ms: int = 0) -> None:
        def work(gateway: Gateway) -> None:
            self.wall.ms += ms
            self.device.advance(ms)
            gateway.tick()

        await self.local.call(work)

    async def press(self) -> None:
        ms = HOLD_MS if self.device.profile == "cyberbrick-core" else BUTTON_DEBOUNCE_MS

        def work(gateway: Gateway) -> None:
            before = self.device.clock()
            self.device.press(ms)
            self.wall.ms += self.device.clock() - before
            gateway.tick()

        await self.local.call(work)

    async def request(
        self, client: ClientSession, cmd: str, duration: int, *, dry: bool = False
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"cmd": cmd, "target": self.target, "args": {"for_ms": duration}}
        if dry:
            args["action"] = "dry_run"
        else:
            told = await call(client, "nm_describe", {"what": "thing", "id": self.thing})
            state = told["thing_state"]
            args.update(
                action="request",
                expect_boot=state["boot"],
                expect_rev=state["rev"],
                expires_ms=5000,
            )
        return await call(client, "nm_request", args)


async def call(client: ClientSession, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    reply = await client.call_tool(tool, args)
    assert reply.structured_content is not None, reply
    return reply.structured_content


@asynccontextmanager
async def session(profile: str) -> AsyncGenerator[tuple[Sample, ClientSession], None]:
    with TemporaryDirectory(prefix="nm-esp32-sim-") as directory:
        sample = Sample(Path(directory), profile)
        sample.local = Local(sample.open, {}, clock=sample.wall, monotonic=sample.wall)
        try:
            server = build_server(sample.local, PRINCIPAL)
            options = server.create_initialization_options()
            async with (
                create_client_server_memory_streams() as (client_io, server_io),
                anyio.create_task_group() as tasks,
            ):
                tasks.start_soon(server.run, *server_io, options)
                async with ClientSession(*client_io, read_timeout_seconds=5) as client:
                    await client.initialize()
                    yield sample, client
                tasks.cancel_scope.cancel()
        finally:
            sample.local.close()
