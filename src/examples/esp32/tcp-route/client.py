"""Read simulated ESP32 facts over a loopback TCP route and MCP."""

import json
import os
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import Any

import anyio
from bundle import build
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from examples.esp32.simulation import PRINCIPAL, Device, call, fixture
from firmware.esp32.net import SocketLoop
from neuromast.contract.canonical import digest
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, SerialSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import record_digest
from neuromast.gateway.tcp_port import TcpEndpoint
from neuromast.gateway.times import parse_iso
from neuromast.mcp.server import build_server
from neuromast.sim.port import Clock
from neuromast.wiring import Local


def serve(listener: socket.socket, device: Device, lost: Event) -> None:
    connection, _ = listener.accept()
    loop = SocketLoop(
        connection, device.node, device.board, device.clock, lambda: not lost.is_set()
    )
    try:
        while loop.step():
            lost.wait(0.001)
    finally:
        loop.close()


def open_gateway(
    device: Device,
    manifest: bytes,
    fw: str,
    endpoint: TcpEndpoint,
    wall: Clock,
) -> tuple[Gateway, Callable[[], None]]:
    maker: dict[str, Any] = json.loads(manifest)
    assert not maker.get("actions")
    with ExitStack() as resources:
        service = resources.enter_context(closing(Service(":memory:", wall)))
        # Open the pairing window locally and use the binary serial stand-in.
        device.press()
        manifest_digest = digest(manifest)
        thing = service.pair(device, maker["version"]["model"], fw, manifest_digest)
        props = {
            ref: prop
            | {
                "forms": [{"href": ref, "op": ["readproperty", "observeproperty"]}],
                "nm:site": {"subject": "room-sensor"},
            }
            for ref, prop in maker["properties"].items()
        }
        installed = {
            "@context": [
                "https://www.w3.org/2022/wot/td/v1.1",
                "https://neuromast.example/ns/v0.5/context.jsonld",
            ],
            "id": thing,
            "title": maker["title"],
            "version": maker["version"] | {"instance": "1"},
            "base": f"nm+tcp://{endpoint.ip}:{endpoint.port}/",
            "securityDefinitions": {"paired": {"scheme": "psk"}},
            "security": ["paired"],
            "nm:site": {
                "installation": "tcp-route",
                "binding": "tcp/nm05",
                "sec": "mac",
                "attest": "vouched",
                "signer": "gateway:simulated-esp32",
                "manifest": manifest_digest,
                "fw": fw,
            },
            "properties": props,
            "actions": {},
        }
        service.put_thing(installed)
        service.register_route(fixture("describe-routes.json")["routes"][0])
        grant = fixture("grant.json")
        grant["subjects"] = ["room-sensor"]
        grant["attention"]["inputs"] = [f"{thing}/{ref}" for ref in props]
        grant["effects"] = []
        grant["scopes"] = ["observe"]
        service.put_grant(grant | {"digest": record_digest(grant)})

        authority = AuthorityClient(InProcess(service), gateway_uid=os.getuid() + 1)
        port = resources.enter_context(closing(endpoint.open()))
        session = SerialSession(port, thing, authority.link_key(thing), reopen=port.reopen)
        session.hello()
        drivers = DriverHost(wall, monotonic=wall)
        drivers.attach(installed, session, simulated=True)
        journal = resources.enter_context(closing(Journal(":memory:", os.urandom(32), wall)))
        gateway = Gateway(journal, drivers, authority, wall, monotonic=wall)
        gateway.tick()
        return gateway, resources.pop_all().close


async def observe(
    local: Local, wall: Clock, lost: Event, wait_for_disconnect: Callable[[], None]
) -> None:
    server = build_server(local, PRINCIPAL)
    async with (
        create_client_server_memory_streams() as (client_io, server_io),
        anyio.create_task_group() as tasks,
    ):
        tasks.start_soon(server.run, *server_io, server.create_initialization_options())
        async with ClientSession(*client_io, read_timeout_seconds=5) as client:
            await client.initialize()
            snapshot = await call(client, "nm_observe", {"mode": "snapshot"})
            facts = {fact["fact"]: fact for fact in snapshot["facts"]}
            assert set(facts) == {"temperature", "contact"}
            for ref, value in (("temperature", 34.5), ("contact", "open")):
                fact = facts[ref]
                assert fact["state"] == "fresh" and fact["simulated"] is True
                assert fact["value"] == value and fact["kind"] == "measured"
                assert fact["producer"].startswith("urn:nm:thing:")
                assert fact["producer"].endswith("/" + ref)
            assert facts["temperature"]["unit"] == "Cel" and "unit" not in facts["contact"]
            print("simulated temperature over TCP: 34.5 Cel from <thing>/temperature")
            print("simulated contact over TCP: open from <thing>/contact")

            lost.set()
            await anyio.to_thread.run_sync(wait_for_disconnect)
            wall.ms += 500
            await local.call(lambda gateway: gateway.tick())
            snapshot = await call(client, "nm_observe", {"mode": "snapshot"})
            missing = {fact["fact"]: fact for fact in snapshot["facts"]}
            assert set(missing) == facts.keys()
            for ref, fact in missing.items():
                assert fact["state"] == "unknown" and fact["value"] is None
                assert fact["why"] == "no_response" and "device link was lost" in fact["detail"]
                assert fact["last_valid"] == {
                    "value": facts[ref]["value"],
                    "observed": facts[ref]["observed"],
                    "age_ms": 500,
                }
            print("simulated link lost: both facts unknown (no_response), last-valid age <masked>")
        tasks.cancel_scope.cancel()


async def main() -> None:
    with TemporaryDirectory(prefix="nm-esp32-tcp-") as temporary:
        bundle = Path(temporary) / "bundle"
        fw = build(bundle)
        manifest = (bundle / "manifest.json").read_bytes()
        device = Device("room-sensor", manifest, fw)
        wall = Clock(parse_iso("2026-11-22T19:00:01Z"))
        lost = Event()
        with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as peer:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(5)
            endpoint = TcpEndpoint.parse(f"127.0.0.1:{listener.getsockname()[1]}")
            finished = peer.submit(serve, listener, device, lost)
            local = Local(
                lambda: open_gateway(device, manifest, fw, endpoint, wall),
                {},
                clock=wall,
                monotonic=wall,
            )
            try:
                await observe(local, wall, lost, lambda: finished.result(timeout=5))
            finally:
                lost.set()
                local.close()
                finished.result(timeout=5)


if __name__ == "__main__":
    anyio.run(main)
