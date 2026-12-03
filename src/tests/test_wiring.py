"""The seam adapter over a real gateway core, and the owner's simulator records. Simulated only."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import anyio
import anyio.to_thread
import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.admission import AuthorityClient, UnixSocket
from neuromast.gateway.driver_host import Port, StdioPort, launch_plan
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.local_socket import SocketServer
from neuromast.mcp.catalogue import BY_NAME
from neuromast.mcp.seam import GatewayError, JsonObject
from neuromast.mcp.tools import Tools
from neuromast.mcp.validate import first_problem
from neuromast.wiring import Local, Opened, StopFirst, token_digest

from .gateway.rig import AGENT, FIXTURES, LAMP, SOIL, Rig, fresh_index, record
from .support import THING, VECTORS

pytestmark = pytest.mark.anyio
HOOK = "https://hooks.example/neuromast"


@pytest.fixture
def local(tmp_path: Path) -> Iterator[Local]:
    """The adapter over the gateway rig, opened and closed on the gateway's own thread."""

    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)  # closed by the adapter, on the thread that opened it
        route = record("describe-routes.json")["routes"][0]
        rig.service.register_route(route | {"delivery": "webhook", "webhook_url": HOOK})
        rig.service.register_route(
            route | {"id": "route:private", "delivery": "webhook", "webhook_url": HOOK + "/private"}
        )
        return rig.gateway, rig.close

    adapter = Local(opener, {token_digest("t-agent"): AGENT})
    yield adapter
    adapter.close()


@pytest.mark.parametrize(
    ("packaged", "design"),
    [
        ("nm-sim-plant.installed.json", "nm-sim-plant.installed.json"),
        ("grant.json", "records/grant.json"),
        ("grant-reader.json", "records/grant-reader.json"),
    ],
)
def test_packaged_owner_fixtures_have_not_drifted(packaged: str, design: str) -> None:
    sim = Path(__file__).resolve().parents[1] / "neuromast" / "sim"
    assert (sim / packaged).read_bytes() == (VECTORS / "fixtures" / design).read_bytes()


def test_the_server_process_imports_no_key_derivation() -> None:
    probe = (
        "import sys, neuromast.wiring, neuromast.mcp.serve, neuromast.mcp.streamable, "
        "neuromast.cli; print('neuromast.gateway.authority' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, check=True)
    assert out.stdout.strip() == b"False"


async def test_a_token_names_its_principal_and_nothing_else(local: Local) -> None:
    assert await local.authenticate("t-agent") == AGENT
    assert await local.authenticate("t-agen") is None
    assert await local.scopes(AGENT) == {"observe", "watch", "act", "stop", "setup"}


async def test_a_read_without_a_grant_is_a_gateway_error(local: Local) -> None:
    with pytest.raises(GatewayError, match="no live grant"):
        await local.describe("agent:nobody", {})


async def test_evidence_returns_the_gateway_refusal_for_an_unknown_handle(local: Local) -> None:
    result = await local.evidence(AGENT, {"handle": "evd:missing"})
    assert result["refused"] == {
        "reason": "denied",
        "field": "handle",
        "enforcer": "gateway",
        "retry": "never",
    }
    assert first_problem(BY_NAME["nm_evidence"].outputs, result) is None


async def test_setup_status_reports_the_installed_thing_and_its_calibration(local: Local) -> None:
    cal = await local.call(lambda core: core.calibrate(AGENT, SOIL, [(10, 0), (20, 1)]))
    tools = Tools(local, AGENT)
    status = await tools.call("nm_setup", {"action": "status", "thing": THING})
    assert not status.is_error
    assert status.structured_content is not None
    (thing,) = status.structured_content["things"]
    assert thing["thing"] == THING and thing["state"] == "paired"
    assert {"ref": "soil_raw", "cal": cal["cal"]} in thing["cal"]
    assert all(item["ref"] != "cover" for item in thing["cal"])
    unknown = await tools.call("nm_setup", {"action": "status", "thing": "missing"})
    assert unknown.structured_content is not None and unknown.structured_content["things"] == []


@pytest.mark.parametrize("action", ["stage", "evaluate", "install", "status"])
async def test_artifact_requires_build_scope_at_the_gateway(local: Local, action: str) -> None:
    with pytest.raises(GatewayError, match="no live grant"):
        await local.artifact(AGENT, {"action": action})


@pytest.mark.parametrize(
    "action", ["candidates", "check", "calibrate_point", "calibrate_commit", "probe_replaced"]
)
async def test_setup_actions_are_wired_to_commissioning(local: Local, action: str) -> None:
    result = await local.setup(AGENT, {"action": action})
    if action == "candidates":
        assert result["candidates"]
    else:
        refused = result["refused"]
        assert isinstance(refused, dict) and refused["field"] == "thing"
    assert first_problem(BY_NAME["nm_setup"].outputs, result) is None


async def test_notes_from_now_are_empty_and_a_delivery_is_journalled(local: Local) -> None:
    page = await local.notes(AGENT, None, frozenset({"wake"}), None, 10, None)
    assert page.notes == [] and page.cursor.startswith("j") and not page.truncated
    await local.record_delivery(AGENT, "occ:basil-0001", "msg_1", "route:dots", "failed", 1)
    deliveries = await local.call(lambda core: list(core.journal.entries(kinds=("delivery",))))
    assert [entry.body["status"] for entry in deliveries] == ["failed"]


async def test_only_an_owner_registered_url_is_a_webhook_route(local: Local) -> None:
    assert await local.webhook_route(AGENT, HOOK) == "route:claude-code"
    assert await local.webhook_route(AGENT, HOOK + "/other") is None
    assert await local.webhook_route(AGENT, HOOK + "/private") is None
    assert await local.webhook_route("agent:second-host-1", HOOK) is None
    card = await local.describe(AGENT, {"what": "routes"})
    assert card["routes"] == [record("describe-routes.json")["routes"][0] | {"delivery": "webhook"}]


class Stalling:
    """A port whose reply to one method never comes, until a waiting stop cuts the wait short."""

    def __init__(self, port: Port, interrupt: Callable[[], bool]) -> None:
        self.port = port
        self.interrupt = interrupt
        self.method: str | None = None
        self.stalled = threading.Event()
        self.resume = threading.Event()
        self.interrupted = False
        self._armed = False

    def write(self, data: bytes) -> None:
        self._armed = self.method is not None and f'"method":"{self.method}"'.encode() in data
        self.port.write(data)

    def read(self) -> bytes:
        if not self._armed:
            return self.port.read()
        self._armed, self.method = False, None
        self.stalled.set()
        self.resume.wait(5)
        self.interrupted = self.interrupt()
        self.port.read()  # the reply is lost
        return b""


def opened(tmp_path: Path, rigs: list[Rig], change: Callable[[Rig], None]) -> Callable[[], Opened]:
    """An opener over a fresh rig, changed on the gateway thread and kept in `rigs`."""

    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)
        change(rig)
        rigs.append(rig)
        return rig.gateway, rig.close

    return opener


async def test_a_request_deadline_runs_from_ingress_not_from_the_gateway_thread(
    tmp_path: Path,
) -> None:
    rigs: list[Rig] = []

    def queued(rig: Rig) -> None:
        rig.gateway.executor.monotonic = lambda: 6000  # it reaches the gateway thread 6 s on

    adapter = Local(opened(tmp_path, rigs, queued), {}, monotonic=lambda: 0)
    try:
        late: Any = await adapter.request(AGENT, rigs[0].ask("c8", 400))
    finally:
        adapter.close()
    assert (late["refused"]["reason"], late["refused"]["field"]) == ("expired", "expires_ms")
    assert rigs[0].cable.writes == 0


async def test_a_stop_goes_ahead_of_a_stalled_read_on_the_gateway_thread(tmp_path: Path) -> None:
    stop_first = StopFirst()
    rigs: list[Rig] = []

    def stalling(rig: Rig) -> None:
        rig.session.port = Stalling(rig.cable, stop_first.interrupting)

    adapter = Local(opened(tmp_path, rigs, stalling), {}, stop_first=stop_first)
    rig = rigs[0]
    port = cast(Stalling, rig.session.port)
    port.method = "write"
    stop = {"action": "stop", "scope": LAMP, "cmd": "s1"}
    stopped, elapsed = None, 10.0

    async def submit_stop() -> None:
        nonlocal stopped, elapsed
        started = time.monotonic()
        stopped = await Tools(adapter, AGENT).call("nm_request", stop)
        elapsed = time.monotonic() - started

    try:
        async with anyio.create_task_group() as tasks:
            try:
                tasks.start_soon(adapter.request, AGENT, rig.ask("c8", 400))
                assert await anyio.to_thread.run_sync(port.stalled.wait, 5)
                tasks.start_soon(submit_stop)
                await anyio.wait_all_tasks_blocked()
            finally:
                port.resume.set()
    finally:
        adapter.close()
    assert port.interrupted and elapsed < 2
    assert stopped is not None and stopped.structured_content is not None
    assert (stopped.structured_content["state"], stopped.structured_content["latched"]) == (
        "safe",
        True,
    )


async def test_a_stop_runs_ahead_of_a_second_queued_read(local: Local) -> None:
    order: list[str] = []
    reading = threading.Event()
    resume = threading.Event()

    def first_read(core: Gateway) -> None:
        order.append("read-1")
        reading.set()
        resume.wait(5)
        assert isinstance(core.drivers.call(THING, "read", {"refs": ["soil_raw"]}), Result)

    def second_read(core: Gateway) -> None:
        assert core.drivers.links[THING].latched == ["lamp"]
        assert isinstance(core.drivers.call(THING, "read", {"refs": ["soil_raw"]}), Result)
        order.append("read-2")

    async with anyio.create_task_group() as tasks:
        try:
            tasks.start_soon(local.call, first_read)
            assert await anyio.to_thread.run_sync(reading.wait, 5)
            tasks.start_soon(local.call, second_read)
            await anyio.wait_all_tasks_blocked()
            assert order == ["read-1"]
            tasks.start_soon(local.request, AGENT, {"action": "stop", "scope": LAMP, "cmd": "s1"})
            await anyio.wait_all_tasks_blocked()
        finally:
            resume.set()
    assert order == ["read-1", "read-2"]
    assert await local.call(lambda core: core.drivers.links[THING].latched) == ["lamp"]


@pytest.mark.parametrize("over_socket", [False, True])
async def test_a_stop_interrupts_an_authority_owned_stdio_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, over_socket: bool
) -> None:
    name = "nm-sim-spectro"
    driver = json.loads((FIXTURES / f"{name}.driver.json").read_text())
    description = json.loads((FIXTURES / f"{name}.installed.json").read_text())
    thing = str(description["id"])
    site = description["nm:site"]
    identity = {
        "manifest": site["manifest"],
        "fw": site["fw"],
        "model": description["version"]["model"],
    }
    script = tmp_path / "stall.py"
    script.write_text(f"""
import json, sys
read = None
rev = 0
latched = []
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "read":
        read = request["id"]
        continue
    if method == "hello":
        result = {{"boot": "t1", "tick": 5000}}
    elif method == "describe":
        result = {identity!r}
    elif method == "stop":
        print(json.dumps({{"jsonrpc": "2.0", "id": read, "result": {{}}}}), flush=True)
        rev += 1
        latched = [request["params"]["scope"]]
        result = {{"cmd": request["params"]["cmd"], "state": "safe", "basis": "reported",
                   "latched": True, "rev": rev}}
    else:
        result = {{"boot": "t1", "rev": rev, "latched": latched}}
    print(json.dumps({{"jsonrpc": "2.0", "id": request["id"], "result": result}}), flush=True)
""")
    driver["entry"] = [sys.executable, "-I", str(script)]
    plan = launch_plan(driver, thing, {"port": "simulated"}, {}, {}, True, None)
    reading = threading.Event()
    write = StdioPort.write

    def mark_read(port: StdioPort, data: bytes) -> None:
        write(port, data)
        if b'"method":"read"' in data:
            reading.set()

    monkeypatch.setattr(StdioPort, "write", mark_read)

    def read(core: Gateway) -> None:
        assert core.drivers.call(thing, "read", {}) is None

    elapsed = float("inf")
    result: JsonObject = {}
    with tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory:
        server: SocketServer | None = None
        thread: threading.Thread | None = None
        rigs: list[Rig] = []

        def attach(rig: Rig) -> None:
            nonlocal server, thread
            rig.service.put_thing(description)
            rig.service.start_adapter(
                plan, tmp_path, gateway_uid=os.getuid(), simulated=True, index=fresh_index(plan)
            )
            authority = rig.authority
            if over_socket:
                socket_path = Path(directory) / "rpc"
                server = SocketServer(socket_path, os.getuid(), rig.service.handle)
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                authority = AuthorityClient(UnixSocket(socket_path, os.getuid()))
            rig.drivers.attach(description, authority.adapter(thing), simulated=True)

        adapter = Local(opened(tmp_path, rigs, attach), {})
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(adapter.call, read)
                assert await anyio.to_thread.run_sync(reading.wait, 5)
                started = time.monotonic()
                result = await adapter.request(
                    AGENT, {"action": "stop", "scope": f"{thing}/acquire", "cmd": "s1"}
                )
                elapsed = time.monotonic() - started
        finally:
            if server is not None and thread is not None:
                server.shutdown()
                thread.join()
                server.server_close()
            adapter.close()
    assert elapsed < 2
    assert (result["state"], result["latched"]) == ("safe", True)


async def test_a_stop_from_a_principal_without_stop_or_act_is_still_refused(local: Local) -> None:
    reader = "agent:second-host-1"
    refused = await Tools(local, reader).call(
        "nm_request", {"action": "stop", "scope": LAMP, "cmd": "s1"}
    )
    assert refused.structured_content is not None
    assert refused.structured_content["refused"]["field"] == "scope"
