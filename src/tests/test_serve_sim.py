"""`neuromast serve --sim` end to end, driven only by the installed `mcp` client. Simulated only."""

import json
import os
import pwd
import socket
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shlex import quote
from typing import Any, ClassVar

import anyio
import httpx2
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from neuromast import Client as NeuromastClient
from neuromast import Options
from neuromast.cli import main
from neuromast.gateway.authority import Service
from neuromast.gateway.console import Console
from neuromast.gateway.executor import as_receipt
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import errors
from neuromast.gateway.times import system_clock
from neuromast.owner import private
from neuromast.owner import setup as setup_simulator
from neuromast.sim.port import FileStore, SimPort
from neuromast.wiring import AUTHORITY, SIM_STATE, read_token

from .gateway.test_console import Authenticator, console_tls

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """One simulator home for the module, paired by the owner's setup as a first server start
    would, so each test that reads its token files can run alone."""
    home = tmp_path_factory.mktemp("neuromast") / "sim"
    setup_simulator(home)
    yield home


def serve(home: Path, *flags: str) -> Client:
    """A client of `neuromast serve --sim` started as a subprocess."""
    command = ["-m", "neuromast.cli", "serve", "--sim", "--home", str(home), "--no-channel"]
    return Client(StdioServerParameters(command=sys.executable, args=[*command, *flags]))


async def call(client: Client, tool: str, **arguments: Any) -> tuple[bool, dict[str, Any]]:
    """Whether the call was a tool error, and its structured content."""
    result = await client.call_tool(tool, arguments)
    return bool(result.is_error), dict(result.structured_content or {})


async def test_an_agent_reads_the_simulator_is_refused_over_the_limit_and_stops(home: Path) -> None:
    async with serve(home, "--act") as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        _, card = await call(client, "nm_describe")
        thing = card["things"][0]
        _, described = await call(client, "nm_describe", what="thing", id=thing["id"])
        setup_error, setup = await call(client, "nm_setup", action="status", thing=thing["id"])
        _, snapshot = await call(client, "nm_observe", mode="snapshot")
        read_at = datetime.now(UTC)
        lamp = f"{thing['id']}/lamp"
        over, refused = await call(
            client, "nm_request", action="dry_run", target=lamp, args={"for_ms": 900}, cmd="c-1"
        )
        stopped_error, stopped = await call(
            client, "nm_request", action="stop", scope=lamp, cmd="c-2"
        )
        _, after = await call(client, "nm_describe", what="thing", id=thing["id"])
    assert listed[:2] == ["nm_describe", "nm_observe"] and "nm_request" in listed
    assert card["simulated"] is True and thing["health"] == "ok"
    assert not setup_error and [entry["thing"] for entry in setup["things"]] == [thing["id"]]
    properties = described["thing"]["properties"]
    facts = {fact["fact"]: fact for fact in snapshot["facts"]}
    for ref, fact in facts.items():
        prop = properties[ref]
        assert fact["kind"] == prop["nm:kind"] and fact.get("unit") == prop.get("unit")
        age_s = (read_at - datetime.fromisoformat(fact["observed"])).total_seconds()
        assert 0 <= age_s < prop["nm:fresh"]["max_age_s"]
    soil = facts["soil_raw"]
    assert soil["simulated"] is True and soil["state"] == "fresh"
    assert over is True
    bound = described["thing"]["actions"]["lamp"]["input"]["properties"]["for_ms"]["maximum"]
    assert refused["refused"] | {"enforcer": "x"} == {
        "reason": "out_of_range",
        "field": "for_ms",
        "value": 900,
        "bound": bound,
        "unit": "ms",
        "enforcer": "x",
        "retry": "never",
        "dry": True,
    }
    assert stopped_error is False and stopped["latched"] is True
    assert "lamp" in after["thing_state"]["latched"]


async def test_the_default_grant_reads_and_cannot_act(home: Path) -> None:
    async with serve(home) as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        _, card = await call(client, "nm_describe")
        lamp = f"{card['things'][0]['id']}/lamp"
        stop = {"action": "stop", "scope": lamp, "cmd": "c-3"}
        result = await client.call_tool("nm_request", stop)
        evidence = await client.call_tool("nm_evidence", {"handle": "evd:none"})
        setup_denied, setup = await call(client, "nm_setup", action="candidates")
    denied = dict(result.structured_content or {})
    assert listed == ["nm_describe", "nm_observe"]
    assert card["scopes"] == ["observe"]
    assert result.is_error is True and denied["refused"]["field"] == "scope"
    assert setup_denied and setup["refused"]["field"] == "scope"
    assert denied["refused"]["retry"] == "after_owner"
    said = getattr(result.content[1], "text", "")
    assert said.endswith("This server runs the simulator: serve with --act for the act grant.")
    # The act grant holds no evidence scope, so --act would not help there.
    assert "only the console can change this" in getattr(evidence.content[1], "text", "")


async def test_setup_commissions_the_simulated_probe_through_mcp(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    async with serve(home, "--act", "--local-stop", "--soil", "28000") as client:
        error, candidates = await call(client, "nm_setup", action="candidates")
        assert not error
        (candidate,) = candidates["candidates"]
        assert candidate["paired"] and candidate["where"] == "console"
        thing = candidate["thing"]
        for step in ("wiring", "health", "stop_seen"):
            error, check = await call(client, "nm_setup", action="check", thing=thing, step=step)
            assert not error and check["passed"] and check["outputs_inhibited"]
        ref = {"thing": thing, "ref": "soil_raw"}
        error, dry = await call(client, "nm_setup", action="calibrate_point", label="dry", **ref)
        assert not error and dry["samples"] == [28000, 28000]
        for action in ("pair", "approve", "write"):
            error, refusal = await call(client, "nm_setup", action=action, thing=thing)
            assert error and not refusal
    async with serve(home, "--act", "--local-stop", "--soil", "18000") as client:
        error, status = await call(client, "nm_setup", action="status", thing=thing)
        assert not error and status["things"][0]["next"] == "check health"
        assert not status["things"][0]["stop_tested"]
        for step in ("health", "stop_seen"):
            error, check = await call(client, "nm_setup", action="check", thing=thing, step=step)
            assert not error and check["passed"] and check["outputs_inhibited"]
        error, moist = await call(
            client, "nm_setup", action="calibrate_point", label="moist", **ref
        )
        assert not error and moist["samples"] == [18000, 18000]
        error, fit = await call(client, "nm_setup", action="calibrate_commit", **ref)
        assert not error and fit["committed"]
        error, status = await call(client, "nm_setup", action="status", thing=thing)
        assert not error and status["things"][0]["state"] == "ready"
        error, replaced = await call(client, "nm_setup", action="probe_replaced", **ref)
        assert not error and replaced["voided_cal"] == fit["cal"]


async def test_shared_account_refuses_an_approved_agent_routine_over_mcp(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    thing = setup_simulator(home, routine_build=True)
    async with serve(home, "--act", "--tick", "60000") as client:
        error, card = await call(client, "nm_describe", what="grant")
        assert not error
        target = card["grant"]["effects"][0]["target"]
        proposal = {
            "id": "routine:scripted-pulse",
            "author": card["grant"]["principal"],
            "label": "Pulse the simulated lamp",
            "steps": [{"do": "write", "target": target, "args": {"for_ms": 100}}],
            "max_run_ms": 10000,
            "max_cost": {"on_ms": 100},
            "on_loss": "stop",
            "expires": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }
        error, made = await call(client, "nm_routine", action="propose", routine=proposal)
        assert not error, made
        error, tested = await call(client, "nm_routine", action="test", id=made["id"])
        assert not error and tested["replay"]["outputs_inhibited"] and tested["replay"]["passed"]
        identity = made["digest"]
        error, staged = await call(
            client, "nm_artifact", action="stage", kind="routine", source=identity
        )
        assert not error and staged["artifact"]["digest"] == identity
        error, evaluation = await call(client, "nm_artifact", action="evaluate", digest=identity)
        assert not error and evaluation["evaluation"]["passed"]
        install_params = {"action": "install", "target": thing, "digest": identity}
        error, pending = await call(
            client, "nm_artifact", **install_params, approval="approval:pending"
        )
        assert error and pending["refused"]["field"] == "approval"
    # Stand in for the owner's console gesture in this simulated integration test.
    with closing(Service(home / AUTHORITY, system_clock)) as service:
        pending_by_kind = {p["kind"]: p for p in service.pending()}
        console = Console(service, 8765)
        service.record_console_approval(console.draft(pending_by_kind["routine"]))
        build = console.draft(pending_by_kind["artifact"])
        service.record_console_approval(build)
    async with serve(home, "--act", "--local-stop", "--tick", "60000") as client:
        error, installed = await call(client, "nm_artifact", **install_params, approval=build["id"])
        assert not error and installed["outputs_inhibited"]
    # Reset the scripted local latches while the simulated node process is closed.
    port = SimPort(store=FileStore(home / SIM_STATE))
    for domain in list(port.node.latched):
        port.node.local_stop(domain, False)
    async with serve(home, "--act", "--tick", "60000") as client:
        error, described = await call(client, "nm_describe", what="thing", id=thing)
        assert not error, described
        state = described["thing_state"]
        error, direct = await call(
            client,
            "nm_request",
            action="request",
            target=target,
            args={"for_ms": 100},
            cmd="direct-pulse",
            expect_boot=state["boot"],
            expect_rev=state["rev"],
            expires_ms=5000,
        )
        assert error and direct["refused"]["field"] == "authority", direct
        error, routine = await call(
            client,
            "nm_request",
            action="run_routine",
            routine=installed["artifact"]["id"],
            digest=identity,
            cmd="scripted-pulse",
        )
        assert error and routine["refused"] == direct["refused"], routine
    service = Service(home / AUTHORITY, system_clock)
    try:
        assert service.db.execute("SELECT COUNT(*) FROM routine_charges").fetchone() == (0,)
    finally:
        service.close()


async def test_the_act_grants_simulated_window_starts_at_pairing(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    async with serve(tmp_path / "sim", "--act") as client:
        error, card = await call(client, "nm_describe", what="grant")
    after = datetime.now(UTC)
    assert not error
    (effect,) = card["grant"]["effects"]
    (left,) = card["left"]["effects"]
    armed = effect["armed"]
    start = datetime.fromisoformat(armed["from"])
    end = datetime.fromisoformat(armed["until"])
    assert before <= start <= after
    assert end - start == timedelta(minutes=15)
    assert left["armed_until"] == armed["until"]
    assert "The simulated window starts at pairing." in card["grant"]["purpose"]
    assert "Live pulses require a separate owner approval." in card["grant"]["purpose"]


async def _pulse(client: Client, cmd: str) -> tuple[bool, dict[str, Any]]:
    _, card = await call(client, "nm_describe")
    thing = card["things"][0]["id"]
    _, record = await call(client, "nm_describe", what="thing", id=thing)
    state = record["thing_state"]
    return await call(
        client,
        "nm_request",
        action="request",
        target=f"{thing}/lamp",
        args={"for_ms": 100},
        cmd=cmd,
        expect_boot=state["boot"],
        expect_rev=state["rev"],
        expires_ms=5000,
    )


async def test_agent_pulses_need_an_isolated_authority(tmp_path: Path) -> None:
    home = tmp_path / "shared"
    async with serve(home, "--act") as client:
        denied, refused = await _pulse(client, "shared")
        assert denied and refused["refused"]["field"] == "authority"
    _assert_simulated_receipt(home, "shared", "shared_account", refused=True)


async def test_agent_stop_receipt_validates_under_a_shared_account(tmp_path: Path) -> None:
    home = tmp_path / "shared-stop"
    async with serve(home, "--act") as client:
        _, card = await call(client, "nm_describe")
        lamp = f"{card['things'][0]['id']}/lamp"
        failed, stopped = await call(
            client, "nm_request", action="stop", scope=lamp, cmd="shared-stop"
        )
        assert not failed
        assert stopped["state"] == "safe" and stopped["basis"] == "reported"
        assert stopped["latched"] is True
    receipt = _assert_simulated_receipt(home, "shared-stop", "shared_account", refused=False)
    assert receipt["action"] == "stop"
    assert receipt["outcome"] == {"state": "safe", "basis": "reported", "latched": True}
    assert "reservation" not in receipt
    assert {check["check"] for check in receipt["checks"]} == {"principal", "grant", "device"}
    assert errors(receipt | {"args": {"for_ms": 100}}, "receipt.schema.json")


@pytest.mark.skipif(os.geteuid() != 0, reason="switching test UIDs needs a privileged runner")
async def test_isolated_simulator_pulse_validates_and_agent_cannot_reach_owner(
    tmp_path: Path,
) -> None:
    accounts = list({p.pw_uid: p for p in pwd.getpwall() if 0 < p.pw_uid < 65534}.values())
    if len(accounts) < 3:
        pytest.skip("the isolated simulator needs three distinct unprivileged OS accounts")
    authority, gateway, agent = accounts[:3]
    with tempfile.TemporaryDirectory(prefix="nm-uids-", dir="/tmp") as directory:
        root = Path(directory)
        root.chmod(0o711)
        db_dir = root / "authority"
        run = root / "run"
        commissioning = root / "pairing"
        for path, mode in ((db_dir, 0o700), (run, 0o755), (commissioning, 0o700)):
            path.mkdir(mode)
            os.chown(path, authority.pw_uid, authority.pw_gid)
        db, rpc = db_dir / "authority.db", run / "rpc"
        home = commissioning / "sim"
        server_cert, server_key, client_ca = (db_dir / name for name in ("cert", "key", "ca"))
        _, owner_tls, _ = console_tls(tmp_path)
        for dest, name in (
            (server_cert, "localhost.pem"),
            (server_key, "localhost.key"),
            (client_ca, "owner-ca.pem"),
        ):
            dest.write_bytes((tmp_path / name).read_bytes())
            dest.chmod(0o600)
            os.chown(dest, authority.pw_uid, authority.pw_gid)
        subprocess.run(
            [sys.executable, "-m", "neuromast.owner", str(home), "--authority-db", str(db)],
            user=authority.pw_uid,
            group=authority.pw_gid,
            extra_groups=[],
            check=True,
            timeout=15,
        )
        gateway_home = root / "sim"
        home.rename(gateway_home)
        for path in [gateway_home, *gateway_home.iterdir()]:
            os.chown(path, gateway.pw_uid, gateway.pw_gid)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        command = [
            sys.executable,
            "-m",
            "neuromast.gateway.authority",
            "--db",
            str(db),
            "--socket",
            str(rpc),
            "--gateway-uid",
            str(gateway.pw_uid),
            "--agent-uid",
            str(agent.pw_uid),
            "--console-port",
            str(port),
            "--console-cert",
            str(server_cert),
            "--console-key",
            str(server_key),
            "--console-client-ca",
            str(client_ca),
        ]
        with subprocess.Popen(
            command, user=authority.pw_uid, group=authority.pw_gid, extra_groups=[]
        ) as service:
            try:
                code_path = db.with_suffix(".console-code")
                with anyio.fail_after(10):
                    while True:
                        assert service.poll() is None
                        if code_path.exists() and rpc.is_socket():
                            try:
                                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                            except ConnectionRefusedError:
                                pass
                            else:
                                break
                        await anyio.sleep(0.02)
                origin = f"https://localhost:{port}"
                _assert_agent_cannot_access_authority(agent, authority, port, rpc, db, tmp_path)
                bootstrap = (
                    "import os,sys; uid,gid = map(int,sys.argv[1:3]); "
                    "os.setgroups([]); os.setgid(gid); os.setuid(uid); "
                    "os.execv(sys.executable, [sys.executable, *sys.argv[3:]])"
                )
                gateway_args = [
                    "-c",
                    bootstrap,
                    str(gateway.pw_uid),
                    str(gateway.pw_gid),
                    "-m",
                    "neuromast.cli",
                    "serve",
                    "--sim",
                    "--home",
                    str(gateway_home),
                    "--act",
                    "--tick",
                    "60000",
                    "--no-channel",
                    "--authority-socket",
                    str(rpc),
                    "--authority-user",
                    authority.pw_name,
                ]
                async with Client(
                    StdioServerParameters(command=sys.executable, args=gateway_args)
                ) as client:
                    denied, refused = await _pulse(client, "unsigned")
                    assert denied and refused["refused"]["field"] == "armed.approval"
                    owner = Authenticator(origin)
                    code = code_path.read_text().strip()
                    async with httpx2.AsyncClient(
                        base_url=origin,
                        verify=owner_tls,
                        trust_env=False,
                        headers={"Origin": origin},
                    ) as browser:
                        options = (
                            await browser.post("/register/options", json={"code": code})
                        ).json()
                        registration = {"code": code, "credential": owner.create(options)}
                        assert (
                            await browser.post("/register", json=registration)
                        ).status_code == 200
                        with closing(sqlite3.connect(db)) as records:
                            pending = records.execute("SELECT id FROM pending").fetchone()[0]
                        options = (
                            await browser.post("/approve/options", json={"pending": pending})
                        ).json()
                        submitted = {"pending": pending, "credential": owner.get(options)}
                        approval = await browser.post("/approve", json=submitted)
                        assert approval.status_code == 200, approval.text
                    denied, accepted = await _pulse(client, "admitted")
                    assert not denied and accepted["state"] in ("accepted", "running", "completed")
                _assert_simulated_receipt(gateway_home, "unsigned", "own_account", refused=True)
                _assert_simulated_receipt(gateway_home, "admitted", "own_account", refused=False)
            finally:
                service.terminate()
                service.wait(timeout=10)


def _assert_simulated_receipt(
    home: Path, cmd: str, placement: str, *, refused: bool
) -> dict[str, Any]:
    key = bytes.fromhex((home / "journal.key").read_text().strip())
    with closing(Journal(home / "journal.db", key, system_clock)) as journal:
        entry = journal.last("receipt", cmd)
        assert entry is not None
        receipt = as_receipt(entry)
    assert receipt["simulated"] is True and receipt["authority"] == placement
    assert receipt["liveness"] == "host_asserted"
    assert ("refused" in receipt) is refused
    assert errors(receipt, "receipt.schema.json") == []
    return receipt


def _assert_agent_cannot_access_authority(
    agent: pwd.struct_passwd,
    authority: pwd.struct_passwd,
    port: int,
    rpc: Path,
    db: Path,
    tls: Path,
) -> None:
    # Runs under the actual agent UID. Give it the public server CA in memory so the
    # console failure establishes lack of a client identity, rather than lack of server trust.
    probe = r"""
import socket, ssl, sys
from pathlib import Path
from neuromast.gateway.local_socket import require_peer

port, rpc, uid, db, code, tls_key, server_ca = sys.argv[1:]
for path in (db, code, tls_key):
    try:
        Path(path).read_bytes()
    except PermissionError:
        pass
    else:
        raise AssertionError(path)
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
    connection.settimeout(5)
    connection.connect(rpc)
    require_peer(connection, int(uid))
    try:
        connection.sendall(b'{"op":"hello"}\n')
        assert connection.recv(1) == b"", "authority answered the agent UID"
    except (BrokenPipeError, ConnectionResetError):
        pass
context = ssl.create_default_context(cadata=server_ca)
context.maximum_version = ssl.TLSVersion.TLSv1_2
with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as connection:
    try:
        context.wrap_socket(connection, server_hostname="localhost").close()
    except ssl.SSLError as error:
        assert error.reason == "SSLV3_ALERT_HANDSHAKE_FAILURE", repr(error)
    else:
        raise AssertionError("console completed TLS without the owner identity")
"""
    subprocess.run(
        [
            sys.executable,
            "-c",
            probe,
            str(port),
            str(rpc),
            str(authority.pw_uid),
            str(db),
            str(db.with_suffix(".console-code")),
            str(tls / "owner.key"),
            (tls / "server-ca.pem").read_text(),
        ],
        user=agent.pw_uid,
        group=agent.pw_gid,
        extra_groups=[],
        check=True,
        timeout=15,
    )


async def test_streamable_http_serves_one_principal_behind_its_bearer_token(home: Path) -> None:
    token = (home / "read.token").read_text().strip()
    command = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(home)]
    async with await anyio.open_process([*command, "--http", "127.0.0.1:0"]) as process:
        assert process.stderr is not None
        lines = BufferedByteReceiveStream(process.stderr)
        line = b""
        with anyio.fail_after(30):
            while b"Streamable HTTP on " not in line:
                line = await lines.receive_until(b"\n", 4096)
        url = line.decode().rpartition(" ")[2]
        hello: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        async with httpx2.AsyncClient() as plain:
            unauthenticated = await plain.post(url, json=hello)
        authorised = httpx2.AsyncClient(headers={"authorization": f"Bearer {token}"})
        async with (
            authorised,
            Client(streamable_http_client(url, http_client=authorised)) as client,
        ):
            listed = [tool.name for tool in (await client.list_tools()).tools]
            _, card = await call(client, "nm_describe")
        async with NeuromastClient(Options(url=url.removesuffix("/mcp"), token=token)) as client:
            inventory = (await client.describe())["cameras"]
            assert any(fact["state"] == "fresh" for fact in await client.observe())
        process.terminate()
        with anyio.fail_after(10):
            await process.wait()
    assert unauthenticated.status_code == 401
    assert listed == ["nm_describe", "nm_observe"] and card["simulated"] is True
    assert isinstance(inventory, dict) and inventory["state"] == "absent"


async def test_one_http_server_serves_the_read_and_act_grants_side_by_side(home: Path) -> None:
    read, act = (home / "read.token").read_text().strip(), (home / "act.token").read_text().strip()
    command = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(home)]
    tokens = ["--token-file", str(home / "read.token"), "--token-file", str(home / "act.token")]
    async with await anyio.open_process([*command, *tokens, "--http", "127.0.0.1:0"]) as process:
        assert process.stderr is not None
        lines = BufferedByteReceiveStream(process.stderr)
        seen: list[bytes] = []
        with anyio.fail_after(30):
            while b"Streamable HTTP on " not in (seen or [b""])[-1]:
                seen.append(await lines.receive_until(b"\n", 4096))
        url = seen[-1].decode().rpartition(" ")[2].removesuffix("/mcp")
        async with (
            NeuromastClient(Options(url=url, token=read)) as reader,
            NeuromastClient(Options(url=url, token=act)) as actor,
        ):
            card: Any = await actor.describe()
            refused = await reader.request(f"{card['things'][0]['id']}/lamp", {"for_ms": 100})
            read_grant: Any = await reader.describe("grant")
            act_grant: Any = await actor.describe("grant")
        process.terminate()
        with anyio.fail_after(10):
            await process.wait()
    assert b"principals agent:second-host-1, agent:claude-code-1" in b"".join(seen)
    assert (read_grant["grant"]["principal"], act_grant["grant"]["principal"]) == (
        "agent:second-host-1",
        "agent:claude-code-1",
    )
    assert getattr(refused, "field", None) == "scope"


def test_stdio_takes_one_token_file(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tokens = ["--token-file", str(home / "read.token"), "--token-file", str(home / "act.token")]
    assert main(["serve", "--sim", "--home", str(home), *tokens]) == 1
    assert "stdio serves one principal" in capsys.readouterr().err


def test_http_refuses_an_address_that_is_not_loopback(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flags = ["serve", "--sim", "--home", str(home), "--http", "192.0.2.1:8765"]
    assert main(flags) == 1
    assert "OAuth for remote clients is not built" in capsys.readouterr().err


def test_a_token_that_names_no_principal_stops_the_server(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    private(tmp_path / "wrong.token", "not-issued\n")
    flags = ["serve", "--sim", "--home", str(home), "--token-file", str(tmp_path / "wrong.token")]
    assert main(flags) == 1
    assert "names no principal" in capsys.readouterr().err


@pytest.mark.parametrize("mode", [0o640, 0o604])
def test_token_reads_require_owner_only_permissions(tmp_path: Path, mode: int) -> None:
    path = tmp_path / "read.token"
    path.write_text("simulated-token\n")
    path.chmod(mode)
    with pytest.raises(PermissionError) as error:
        read_token(path)
    assert f"chmod 600 {quote(str(path))}" in str(error.value)


def test_token_reads_refuse_a_symlink_to_a_private_file(tmp_path: Path) -> None:
    target = tmp_path / "simulated-token"
    target.write_text("simulated-token\n")
    target.chmod(0o600)
    path = tmp_path / "read.token"
    path.symlink_to(target)
    with pytest.raises(PermissionError, match="symlink"):
        read_token(path)


def test_token_reads_require_the_effective_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "read.token"
    path.write_text("simulated-token\n")
    path.chmod(0o600)
    monkeypatch.setattr(os, "geteuid", lambda: path.stat().st_uid + 1)
    with pytest.raises(PermissionError, match="owned by the current account"):
        read_token(path)


def test_token_reads_require_a_regular_file(tmp_path: Path) -> None:
    path = tmp_path / "read.token"
    path.mkdir(mode=0o700)
    with pytest.raises(PermissionError, match="regular file"):
        read_token(path)


@pytest.mark.parametrize("name", ["tokens.json", "journal.key"])
def test_simulator_refuses_public_secret_files(
    tmp_path: Path, name: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_server(*args: object) -> None:
        pytest.fail("the simulator accepted an insecure secret file")

    monkeypatch.setattr("neuromast.cli._run", unexpected_server)
    home = tmp_path / "sim"
    setup_simulator(home)
    path = home / name
    path.chmod(0o644)
    assert main(["serve", "--sim", "--home", str(home)]) == 1
    assert f"chmod 600 {quote(str(path))}" in capsys.readouterr().err


def test_a_partly_set_up_home_is_refused_and_left_alone(tmp_path: Path) -> None:
    (tmp_path / "authority.db").write_bytes(b"")
    command = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(tmp_path)]
    done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 1 and done.stdout == b""
    assert b"is not empty; remove it" in done.stderr
    assert b"the owner's setup of the simulator failed" in done.stderr
    assert [p.name for p in tmp_path.iterdir()] == ["authority.db"]


async def test_the_soil_fixture_tells_a_dry_pot_from_an_unplugged_probe(home: Path) -> None:
    soil: dict[str, dict[str, Any]] = {}
    for count in ("28000", "open"):
        async with serve(home, "--soil", count) as client:
            _, snapshot = await call(client, "nm_observe", mode="snapshot")
        soil[count] = next(fact for fact in snapshot["facts"] if fact["fact"] == "soil_raw")
    dry, unplugged = soil["28000"], soil["open"]
    assert (dry["value"], dry["state"], dry["simulated"]) == (28000, "fresh", True)
    assert (unplugged["value"], unplugged["state"]) == (None, "unknown")
    assert unplugged["why"] == "open_circuit" and unplugged["last_valid"]["value"] == 28000


def test_the_simulators_fixtures_need_sim(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    private(tmp_path / "token", "fixture-token\n")
    flags = ["serve", "--gateway", f"{__name__}:looping", "--token-file", str(tmp_path / "token")]
    assert main([*flags, "--soil", "open"]) == 1
    assert "add --sim" in capsys.readouterr().err


class Looping:
    """A gateway with its own loop and a close, as a `--gateway` factory may return."""

    made: ClassVar[list["Looping"]] = []

    def __init__(self) -> None:
        self.ticks = 0
        self.closed = False
        self._ticked: anyio.Event | None = None
        Looping.made.append(self)

    def ticked(self) -> anyio.Event:
        """Set once the loop has ticked; made inside the running event loop, on first use."""
        if self._ticked is None:
            self._ticked = anyio.Event()
        return self._ticked

    async def authenticate(self, token: str) -> str | None:
        return "local-observer" if token == "fixture-token" else None

    async def run(self) -> None:
        self.ticks += 1
        self.ticked().set()
        await anyio.sleep_forever()

    def close(self) -> None:
        self.closed = True


def looping() -> Looping:
    """The factory `serve --gateway` names in these tests."""
    return Looping()


@pytest.mark.parametrize(("token", "status"), [("fixture-token", 0), ("not-issued", 1)])
def test_serve_gateway_runs_the_gateways_loop_and_closes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, token: str, status: int
) -> None:
    async def served(gateway: Looping, token: str, *, push_notes: bool) -> None:
        with anyio.fail_after(5):
            await gateway.ticked().wait()

    monkeypatch.setattr("neuromast.mcp.serve.serve_stdio", served)
    private(tmp_path / "token", token + "\n")
    flags = ["serve", "--gateway", f"{__name__}:looping", "--token-file", str(tmp_path / "token")]
    assert main(flags) == status
    assert Looping.made[-1].closed and (Looping.made[-1].ticks > 0) == (status == 0)


def test_the_owner_step_closes_an_empty_home_other_accounts_could_read(tmp_path: Path) -> None:
    home = tmp_path / "open"
    home.mkdir(mode=0o755)
    setup_simulator(home)
    assert home.stat().st_mode & 0o777 == 0o700
    secret_files = ("sim.json", "authority.db", "tokens.json", "journal.key", "read.token")
    assert all((home / name).stat().st_mode & 0o077 == 0 for name in secret_files)


async def test_an_owner_issued_build_token_takes_artifacts_through_mcp(tmp_path: Path) -> None:
    from neuromast.gateway.authority import Service
    from neuromast.gateway.console import Console
    from neuromast.gateway.times import system_clock
    from neuromast.owner import setup

    from .gateway.test_console import Authenticator

    home = tmp_path / "artifacts"
    thing = setup(home, build=True)
    async with serve(home, "--act") as client:
        error, stopped = await call(
            client, "nm_request", action="stop", scope=f"{thing}/all", cmd="artifact-stop"
        )
        assert not error and stopped["latched"]
    async with serve(home, "--token-file", str(home / "build.token")) as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        assert listed == ["nm_describe", "nm_observe", "nm_artifact"]
        error, staged = await call(
            client, "nm_artifact", action="stage", kind="model", source="sim-soil-baseline@1"
        )
        assert not error and staged["artifact"]["state"] == "staged"
        identity = staged["artifact"]["digest"]
        error, replay = await call(client, "nm_artifact", action="evaluate", digest=identity)
        assert not error and replay["evaluation"]["network_off"] is True
        install = {"action": "install", "digest": identity, "target": thing}
        error, waiting = await call(client, "nm_artifact", **install, approval="approval:pending")
        assert error and waiting["refused"]["field"] == "approval"
        service = Service(home / "authority.db", system_clock)
        try:
            console = Console(service, 8765, setup_code="simulated-owner")
            owner = Authenticator(console.origin)
            console.register(
                "simulated-owner", owner.create(console.registration_options("simulated-owner"))
            )
            (pending,) = service.pending()
            pending_id = pending["id"]
            approval = console.approve(pending_id, owner.get(console.approval_options(pending_id)))
        finally:
            service.close()
        error, status = await call(client, "nm_artifact", action="status", digest=identity)
        assert not error and status["artifact"]["approval"] == approval["id"]
        error, installed = await call(client, "nm_artifact", **install, approval=approval["id"])
        assert not error and installed["outputs_inhibited"] and installed["shadow"]


async def test_owner_can_issue_simulator_credentials_for_a_routine_artifact(tmp_path: Path) -> None:
    from neuromast.gateway.authority import Service
    from neuromast.gateway.console import Console
    from neuromast.gateway.times import system_clock

    from .gateway.rig import record
    from .gateway.test_console import Authenticator
    from .support import THING

    home = tmp_path / "routine-artifact"
    subprocess.run(
        [sys.executable, "-m", "neuromast.owner", str(home), "--routine-build"], check=True
    )
    async with serve(home, "--act", "--tick", "60000") as client:
        listed = {tool.name for tool in (await client.list_tools()).tools}
        assert {"nm_artifact", "nm_routine"} <= listed
        error, card = await call(client, "nm_describe")
        assert not error
        thing = card["things"][0]["id"]
        proposal: dict[str, Any] = json.loads(
            json.dumps(record("routine-propose-call.json")).replace(THING, thing)
        )
        proposal["routine"]["expires"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        error, proposed = await call(client, "nm_routine", **proposal)
        assert not error and proposed["state"] == "proposed"
        error, replay = await call(client, "nm_routine", action="test", id=proposed["id"])
        assert not error and replay["replay"]["passed"] and replay["replay"]["outputs_inhibited"]
        identity = proposed["digest"]
        error, staged = await call(
            client, "nm_artifact", action="stage", kind="routine", source=identity
        )
        assert not error and staged["artifact"]["digest"] == identity
        error, evaluated = await call(client, "nm_artifact", action="evaluate", digest=identity)
        assert not error and evaluated["evaluation"]["passed"]
        install = {"action": "install", "digest": identity, "target": thing}
        error, waiting = await call(client, "nm_artifact", **install, approval="approval:pending")
        assert error and waiting["refused"]["field"] == "approval"
        service = Service(home / "authority.db", system_clock)
        try:
            console = Console(service, 8765, setup_code="simulated-owner")
            owner = Authenticator(console.origin)
            console.register(
                "simulated-owner", owner.create(console.registration_options("simulated-owner"))
            )
            pending = {record["kind"]: record for record in service.pending()}
            assert pending["routine"]["scope"] == "act" and pending["artifact"]["scope"] == "build"
            ident = pending["artifact"]["id"]
            approval = console.approve(ident, owner.get(console.approval_options(ident)))
        finally:
            service.close()
        error, stopped = await call(
            client, "nm_request", action="stop", scope=f"{thing}/all", cmd="routine-install-stop"
        )
        assert not error and stopped["latched"]
        error, installed = await call(client, "nm_artifact", **install, approval=approval["id"])
        assert not error and installed["outputs_inhibited"]
        assert installed["artifact"]["routine"]["digest"] == identity
