"""Run the Neuromast server, simulator and local diagnostic tools."""

import argparse
import errno
import importlib
import importlib.util
import json
import os
import pwd
import re
import sqlite3
import sys
from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, cast

from neuromast.errors import NeuromastError
from neuromast.interpreter import module as python_module

if TYPE_CHECKING:
    from neuromast.conformance.report import Report
    from neuromast.conformance.routes import ReadRoute
    from neuromast.mcp.attached import Attachment
    from neuromast.mcp.seam import Gateway


# Agent and fleet commands skip the package resource reader used by conformance.
DEFAULT_VECTORS = Path(__file__).resolve().parent / "data" / "vectors"
_SERVER_ENTRY = "neuromast.mcp.serve"
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f]")


def _shown(text: object) -> str:
    """Text from a device or an installed description, with C0, DEL and C1 made visible."""
    return _CONTROL.sub(lambda match: f"\\x{ord(match.group()):02x}", str(text))


def _account_uid(user: str) -> int:
    """The UID of the authority's OS account, or a CLI error naming the option to fix."""
    try:
        return pwd.getpwnam(user).pw_uid
    except KeyError:
        raise ValueError(
            f"the authority account {user!r} was not found on this host. "
            "Choose an existing unprivileged account for --authority-user, "
            "or create a dedicated one, then run the authority service under it"
        ) from None


def _serve(args: argparse.Namespace) -> int:
    import subprocess
    from tempfile import TemporaryDirectory

    from neuromast.gateway.admission import UnixSocket
    from neuromast.mcp.streamable import loopback_address
    from neuromast.wiring import ACT_TOKEN, JOURNAL_KEY, READ_TOKEN, Local, default_home, read_token

    if args.sim == (args.gateway is not None):
        raise ValueError("choose --sim, or --gateway MODULE:FACTORY with --token-file")
    if args.fleet_demo and not args.sim:
        raise ValueError("--fleet-demo needs --sim for a temporary sensor simulation")
    if args.fleet_home is not None and args.sim:
        raise ValueError("use --fleet-demo with --sim, or --gateway with --fleet-home")
    if args.fleet_access is not None and args.fleet_home is None:
        raise ValueError("--fleet-access needs an explicit --fleet-home")
    if args.http and (args.fleet_home is not None or args.fleet_demo):
        raise ValueError("fleet tools require a single stdio principal, omit --http")
    fixtures = _fixtures(args)
    if fixtures and not args.sim:
        raise ValueError(
            "--soil, --local-stop, --lose-reply and --tick set up the simulator; add --sim"
        )
    authority_socket = None
    if (args.authority_socket is None) != (args.authority_user is None):
        raise ValueError("supply --authority-socket and --authority-user together")
    if args.authority_socket is not None:
        if not args.sim:
            raise ValueError("add --sim, or configure authority access in the gateway factory")
        uid = _account_uid(args.authority_user)
        if uid in (0, os.geteuid()) or os.geteuid() == 0:
            raise ValueError("the authority and gateway need distinct unprivileged accounts")
        authority_socket = UnixSocket(args.authority_socket, uid)
    address = loopback_address(args.http) if args.http else None
    token_files: list[Path] = args.token_file or []
    if len(token_files) > 1 and address is None:
        raise ValueError(
            "stdio serves one principal: give one --token-file, "
            "or add --http HOST:PORT to serve several clients from one gateway"
        )
    if not args.sim:
        if not token_files:
            raise ValueError("configure --gateway and --token-file for the local gateway")
        module_name, sep, factory_name = str(args.gateway).partition(":")
        if not sep or not module_name or not factory_name:
            raise ValueError("--gateway must name a local module and factory as MODULE:FACTORY")
        factory = getattr(importlib.import_module(module_name), factory_name, None)
        if not callable(factory):
            raise ValueError("--gateway must name a callable gateway factory")
        tokens = [read_token(path) for path in token_files]
        fleet = None
        if args.fleet_home is not None:
            from neuromast.fleet.runtime import Fleet
            from neuromast.fleet.server import Surface
            from neuromast.mcp.attached import Attachment

            with Fleet(args.fleet_home) as site:
                site.site()
            fleet = Attachment(Surface(args.fleet_home, args.fleet_access or "read"))
        gateway = cast("Callable[[], Gateway]", factory)()
        return _until_closed(gateway, tokens, address, not args.no_channel, fleet)
    home: Path = args.home or default_home()
    if (home.exists() and not home.is_dir()) or (home.parent.exists() and not home.parent.is_dir()):
        raise ValueError("the simulator needs a directory. Choose a writable private --home")
    if not os.path.lexists(home / JOURNAL_KEY):  # the owner's setup writes it last
        if authority_socket is not None:
            raise ValueError("the owner must pair the simulator with the external authority first")
        owner = python_module("neuromast.owner", str(home))
        # Its stdout is closed: on stdio, this process's stdout is the MCP channel.
        if subprocess.run(owner, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode:
            raise OSError(
                "the owner's setup of the simulator failed. Keep the original state and "
                "choose a new writable directory with --home"
            )
    token_files = token_files or [home / (ACT_TOKEN if args.act else READ_TOKEN)]
    tokens = [read_token(path) for path in token_files]
    if args.fleet_demo:
        from neuromast.fleet.cli import initialize_demo
        from neuromast.fleet.server import Surface
        from neuromast.mcp.attached import Attachment

        with TemporaryDirectory(prefix="nm-fleet-") as directory:
            initialize_demo(Path(directory), run=False)
            demo = Attachment(Surface(Path(directory), "operate"), simulated=True)
            gateway = Local.sim(home, fixtures, authority_socket=authority_socket)
            return _until_closed(
                gateway, tokens, address, not args.no_channel, demo, simulator=True
            )
    gateway = Local.sim(home, fixtures, authority_socket=authority_socket)
    return _until_closed(gateway, tokens, address, not args.no_channel, simulator=True)


def _until_closed(
    gateway: "Gateway",
    tokens: list[str],
    address: tuple[str, int] | None,
    push_notes: bool,
    fleet: "Attachment | None" = None,
    *,
    simulator: bool = False,
) -> int:
    """Serve with the gateway's own loop beside the server, if it has one (`run`), and close
    the gateway afterwards, if it can be closed (`close`)."""
    import asyncio
    import signal
    import threading

    loop, close = getattr(gateway, "run", None), getattr(gateway, "close", None)
    run = cast("Callable[[], Coroutine[None, None, None]] | None", loop if callable(loop) else None)

    async def serve() -> None:
        if not simulator or threading.current_thread() is not threading.main_thread():
            await _run(gateway, tokens, address, push_notes, run, fleet)
            return
        # After draining, uvicorn forwards SIGTERM to the previous handler.
        # Cancel the simulator at an async boundary so close() reaps both children.
        owner = asyncio.current_task()
        assert owner is not None
        event_loop = asyncio.get_running_loop()
        terminating = False

        def terminate(signum: int, frame: object) -> None:
            nonlocal terminating
            if not terminating:
                terminating = True
                event_loop.call_soon_threadsafe(owner.cancel)

        previous = signal.signal(signal.SIGTERM, terminate)
        try:
            await _run(gateway, tokens, address, push_notes, run, fleet)
        except asyncio.CancelledError:
            if not terminating:
                raise
        finally:
            signal.signal(signal.SIGTERM, previous)

    try:
        asyncio.run(serve())
    finally:
        if callable(close):
            close()
    return 0


def _fixtures(args: argparse.Namespace) -> list[str]:
    """nm-sim's options for the simulator's fixtures, as `serve --sim` was given them."""
    flags = ["--soil", str(args.soil)] if args.soil is not None else []
    if args.local_stop:
        flags.append("--local-stop")
    flags += ["--lose-reply", str(args.lose_reply)] if args.lose_reply else []
    return flags + (["--tick", str(args.tick)] if args.tick else [])


async def _run(
    gateway: "Gateway",
    tokens: list[str],
    address: tuple[str, int] | None,
    push_notes: bool,
    loop: "Callable[[], Coroutine[None, None, None]] | None" = None,
    fleet: "Attachment | None" = None,
) -> None:
    """Serve until the client leaves, with the gateway's loop beside the server if it has one.

    Over stdio `tokens` holds one token; over HTTP each names a principal to serve."""
    import anyio

    from neuromast.mcp.serve import serve_stdio
    from neuromast.mcp.streamable import serve_http

    for index, token in enumerate(tokens, 1):  # before the task group, to fail plainly
        if await gateway.authenticate(token) is None:
            which = f"token {index} of {len(tokens)}" if len(tokens) > 1 else "the token"
            raise PermissionError(f"{which} names no principal; the owner issues one")
    async with anyio.create_task_group() as tasks:
        if loop is not None:
            tasks.start_soon(loop)
        if fleet is not None:
            if address is not None or len(tokens) != 1:
                raise ValueError("attach fleet tools to a single stdio principal")
            await serve_stdio(gateway, tokens[0], push_notes=push_notes, fleet=fleet)
        elif address is None:
            await serve_stdio(gateway, tokens[0], push_notes=push_notes)
        else:
            await serve_http(gateway, tokens, *address)
        tasks.cancel_scope.cancel()


def _pair(args: argparse.Namespace) -> int:
    import secrets

    from neuromast.conformance.transport import (
        Exchange,
        SimLinePort,
        Target,
        open_target,
        pair_simulated,
    )
    from neuromast.sim.port import Memory, SimPort

    target = Target.parse(args.target)
    if target.binding == "stdio":
        raise ValueError("stdio installations are approved in the local owner console")
    if target.binding == "serial":
        if args.state:
            raise ValueError("--state is for the simulator")
        with open_target(target) as port:
            probe = Exchange(port, True).request("describe", {}, "describe.probe_result")
        print(json.dumps(probe))
        print(
            "Probe complete. Follow the board's bench card to pair locally.",
            file=sys.stderr,
        )
        return 1
    state: Path | None = args.state
    if state is None:
        raise ValueError(
            "simulated pairing requires --state for the simulator's private state file"
        )
    store = Memory()
    port = SimPort(store=store)
    port.node.open_window()
    thing = pair_simulated(Exchange(SimLinePort(port), True), secrets.token_bytes(32))
    fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        json.dump(store.load(), output)
    print(json.dumps({"thing": thing, "evidence_grade": "simulated"}))
    return 0


def _route_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--target", default="sim", help="sim, serial:/dev/..., stdio:command, or tcp:host:port"
    )
    parser.add_argument(
        "--allow-non-loopback-tcp",
        action="store_true",
        help="allow a TCP endpoint outside loopback. Untested on a network",
    )
    parser.add_argument("--thing", help="expected thing id; stdio can read it from --config")
    parser.add_argument(
        "--link-key-file", type=Path, help="serial or TCP link key in a private hex file"
    )
    parser.add_argument(
        "--read-ref", action="append", default=[], help="input to read; repeat as needed"
    )
    parser.add_argument("--authority-socket", type=Path, help="installed authority Unix socket")
    parser.add_argument("--authority-user", help="expected dedicated authority OS account")


def _target(args: argparse.Namespace) -> "ReadRoute":
    from neuromast.conformance.routes import ReadRoute
    from neuromast.conformance.transport import Target
    from neuromast.gateway.tcp_port import TcpEndpoint

    address: str = args.target
    thing: str | None = args.thing
    if address.startswith("tcp:"):
        endpoint = TcpEndpoint.parse(
            address.removeprefix("tcp:"), allow_non_loopback=args.allow_non_loopback_tcp
        )
        return ReadRoute(endpoint, thing, args.link_key_file, tuple(args.read_ref))
    target = Target.parse(address)
    if target.binding == "stdio" and thing is None:
        for position, argument in enumerate(target.command[1:], 1):
            name, equals, value = argument.partition("=")
            if name == "--config":
                if not equals and position + 1 < len(target.command):
                    value = target.command[position + 1]
                if value:
                    config = json.loads(Path(value).read_bytes())
                    if isinstance(config, dict):
                        candidate = cast(dict[str, object], config).get("thing")
                        if isinstance(candidate, str):
                            thing = candidate
                break
    return ReadRoute(target, thing, args.link_key_file, tuple(args.read_ref))


def _version(package: str) -> str | None:
    """The version of an importable package; a source tree on PYTHONPATH has no distribution."""
    import importlib.metadata

    try:
        module = importlib.import_module(package)
    except ImportError:
        return None
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        version = getattr(module, "__version__", None)
        return version if isinstance(version, str) else "(version unknown)"


def _doctor(args: argparse.Namespace) -> int:
    import asyncio

    from neuromast.conformance.report import Report
    from neuromast.conformance.routes import ReadRoute

    route = _target(args)
    if route.target.binding == "sim" and not route.refs:
        route = ReadRoute(route.target, None, None, ("soil_raw",))
    print(f"Python {sys.version.split()[0]} on {sys.platform}")
    failed = False
    for package in ("neuromast", "jsonschema", "mcp"):
        version = _version(package)
        if version is None:
            print(f"FAIL  {package} is unavailable")
            failed = True
        else:
            print(f"PASS  {package} {version}")
    if (
        importlib.util.find_spec("neuromast.mcp") is None
        or importlib.util.find_spec(_SERVER_ENTRY) is None
    ):
        print("FAIL  MCP server entry point is unavailable; reinstall neuromast")
        failed = True
    else:
        print("PASS  MCP stdio entry point found")
    if DEFAULT_VECTORS.is_dir():
        print("PASS  default vector inputs found")
    else:
        print("FAIL  default vector inputs absent; reinstall neuromast")
        failed = True
    report = Report(route.target.binding, "simulated")
    if args.url:
        captures = asyncio.run(_doctor_http(args.url, args.token_file))
    else:
        route.check(report)
        captures = _doctor_route(route)
    _authority_check(args, report)
    for check in report.checks:
        print(f"{check.verdict.upper():4}  {check.id}  {_shown(check.detail)}")
    # The existing route-check stream is used by scripts. Inventory is a diagnostic
    # on that path and the result of the explicit MCP inventory query.
    _print_cameras(captures, sys.stdout if args.url else sys.stderr)
    return int(failed or any(check.verdict == "fail" for check in report.checks))


async def _doctor_http(url: str, token_file: Path | None) -> Mapping[str, Any]:
    from neuromast.client import Client, Options
    from neuromast.wiring import read_token

    token = read_token(token_file) if token_file else None
    async with Client(Options(url=url, token=token)) as client:
        card = await client.describe()
    if "cameras" not in card:
        raise ValueError("the MCP server lacks camera inventory; update the server and retry")
    return cast(Mapping[str, Any], card["cameras"])


def _doctor_route(route: "ReadRoute") -> Mapping[str, Any]:
    import base64

    from neuromast.conformance.transport import Exchange, Target, open_target
    from neuromast.contract.canonical import digest
    from neuromast.gateway.inventory import absent, capture_diagnostic, unavailable

    if route.target.binding == "sim":
        return absent("The simulated plant route declares no capture input.")
    if route.target.binding != "stdio":
        return absent(
            "No capture node was verified on the selected route. Query its gateway with --url."
        )
    try:
        assert isinstance(route.target, Target)
        with open_target(route.target) as port:
            exchange = Exchange(port, False)
            exchange.request(
                "hello", {"v": "nm05", "thing": route.thing, "rx": 8192}, "hello.result_stdio"
            )
            identity = exchange.request("describe", {}, "describe.result")
            manifest = bytearray()
            total = 1
            for part in range(128):
                reply = exchange.request("describe", {"part": part}, "describe.part_result")
                if part == 0:
                    total = int(cast(int, reply["of"]))
                if (
                    reply["part"] != part
                    or reply["of"] != total
                    or reply["manifest"] != identity["manifest"]
                ):
                    raise ValueError("the device changed its manifest during inspection")
                manifest.extend(base64.b64decode(str(reply["b64"]), validate=True))
                if part + 1 == total:
                    break
            if digest(bytes(manifest)) != identity["manifest"]:
                raise ValueError("the device's manifest digest did not match")
            maker: dict[str, Any] = json.loads(manifest)
            refs = [
                ref
                for ref, prop in maker.get("properties", {}).items()
                if prop.get("nm:type") == "capture"
            ]
            if not refs:
                return absent("The selected route's manifest declares no capture input.")
            read = exchange.request("read", {"refs": refs}, "read.result")
            missing = cast(list[Mapping[str, str]], read.get("unknown", []))
            reasons = {item["n"]: item["why"] for item in missing}
            frames = {item["n"] for item in cast(list[Mapping[str, str]], read.get("captures", []))}
            captures: list[dict[str, str]] = []
            for ref in refs:
                status = (
                    {"state": "ready"}
                    if ref in frames
                    else capture_diagnostic(reasons.get(ref, "no_response"))
                )
                captures.append({"ref": ref, **status})
            return {
                "state": "present",
                "nodes": [{"id": route.thing, "title": maker["title"], "captures": captures}],
            }
    except (OSError, EOFError, ValueError, KeyError) as error:
        return unavailable(
            "unknown",
            "no_response",
            str(error),
            "Check the selected route or run doctor against its gateway with --url.",
        )


def _print_cameras(inventory: Mapping[str, Any], output: IO[str]) -> None:
    state = inventory["state"]
    if state != "present":
        print(
            _shown(f"Camera inventory {state}: {inventory['cause']} {inventory['next']}"),
            file=output,
        )
    for node in inventory.get("nodes", []):
        if conflict := node.get("route_conflict"):
            print(
                _shown(
                    f"Camera {node['id']} {node['title']}: route conflict. "
                    f"{conflict['cause']} {conflict['next']}"
                ),
                file=output,
            )
        for capture in node["captures"]:
            print(
                _shown(
                    f"Camera {node['id']} {node['title']} / {capture['ref']}: {capture['state']} "
                    f"{capture.get('cause', '')} {capture.get('next', '')}".rstrip()
                ),
                file=output,
            )


def _authority_check(args: argparse.Namespace, report: "Report") -> None:
    import socket

    from neuromast.gateway.admission import UnixSocket
    from neuromast.gateway.local_socket import require_peer

    if (args.authority_socket is None) != (args.authority_user is None):
        raise ValueError("supply --authority-socket and --authority-user together")
    ident = "route/DC-29"
    try:
        if args.authority_socket is not None:
            uid = _account_uid(args.authority_user)
            if uid in (0, os.geteuid()):
                raise ValueError("the authority must use a distinct unprivileged account")
            hello = UnixSocket(args.authority_socket, uid).call({"op": "hello"})
            if hello.get("uid") != uid:
                raise ValueError("the configured authority did not confirm its account")
            detail = (
                "Configured authority UID verified by the kernel. "
                "Deployment ACLs, agent access and adapter account isolation remain site checks."
            )
        else:
            left, right = socket.socketpair()
            with left, right:
                require_peer(left, os.geteuid())
                try:
                    require_peer(right, os.geteuid() + 1)
                except PermissionError:
                    pass
                else:
                    raise ValueError("the peer check accepted the wrong UID")
            detail = (
                "Simulated peer credential check passed. "
                "Account separation on the deployed OS is unverified without a configured service."
            )
    except (OSError, EOFError, ValueError, KeyError) as error:
        report.add(ident, "placement", "fail", str(error), grade="simulated")
        return
    report.add(ident, "placement", "pass", detail, grade="simulated")


def _conformance(args: argparse.Namespace) -> int:
    from neuromast.conformance.report import Grade, Report, rule_map_lines
    from neuromast.conformance.vectors import VectorInputError, replay

    route = _target(args)
    grade = cast(Grade, args.evidence_grade)
    reference = (args.evidence_reference or "").strip() or None
    if route.target.binding == "sim" and (grade != "simulated" or reference):
        raise ValueError(
            "the simulator always reports simulated evidence. "
            "Run it with --evidence-grade simulated and no --evidence-reference, "
            "or pass --target for an external route"
        )
    if grade != "simulated" and not reference:
        raise ValueError("provide an evidence reference for an externally measured grade")
    report = Report(route.target.binding, grade, reference)
    if route.target.binding == "sim":
        try:
            replay(args.vectors, report)
        except (OSError, ValueError, IndexError, KeyError) as error:
            detail = f"Vector inputs could not be replayed ({type(error).__name__})."
            if isinstance(error, VectorInputError):
                detail = f"Vector inputs could not be replayed: {error}."
            if not args.vectors.is_dir():
                detail = "Vector directory is missing. Supply --vectors with the v0.5 vectors."
            report.add("vectors/input", "N", "fail", detail)
    else:
        route.check(report)
        report.add(
            "route/fixture",
            "N",
            "skip",
            "Full vector replay needs the simulator's fixed clock, inputs and fault controls.",
        )
    if args.rules or args.authority_socket is not None or args.authority_user is not None:
        _authority_check(args, report)
    table = sys.stderr if args.json == "-" else sys.stdout
    print(f"Evidence grade {report.grade}", file=table)
    print(f"{'Group':<12} {'Pass':>5} {'Fail':>5} {'Skip':>5}", file=table)
    for group, passed, failed, skipped in report.groups():
        print(f"{group:<12} {passed:5d} {failed:5d} {skipped:5d}", file=table)
    for check in report.checks:
        if check.verdict == "fail" or check.id == "route/DC-29":
            print(f"{check.verdict.upper():4}  {check.id}  {_shown(check.detail)}", file=table)
    if args.rules:
        print(*rule_map_lines(), sep="\n", file=table)
    if args.json == "-":
        print(report.json())
    elif args.json:
        with Path(args.json).open("x", encoding="utf-8") as output:
            output.write(report.json() + "\n")
    return int(any(check.verdict == "fail" for check in report.checks))


_EXPECTED = (OSError, EOFError, ValueError, ImportError, NeuromastError, sqlite3.Error)


def _causes(error: Exception) -> list[Exception]:
    """Unwrap task group failures only when all of them are ordinary command errors."""
    if isinstance(error, ExceptionGroup):
        failures = cast(ExceptionGroup[Exception], error).exceptions
        return [item for child in failures for item in _causes(child)]
    if not isinstance(error, _EXPECTED):
        raise error
    return [error]


def _diagnostic(command: str, error: Exception) -> str:
    if isinstance(error, OSError) and error.errno == errno.EADDRINUSE:
        return (
            "the HTTP port is already in use. Choose a free loopback port "
            "or use --http 127.0.0.1:0 to have the system choose one"
        )
    if isinstance(error, sqlite3.Error):
        return "cannot open local state. Check permissions and integrity before retrying"
    if isinstance(error, ImportError) and command == "serve":
        return (
            "cannot import the gateway or a dependency. Check --gateway MODULE:FACTORY "
            "and install it in this Python environment"
        )
    return _shown(error)


def main(argv: list[str] | None = None) -> int:
    """Dispatch a Neuromast command and return its exit status."""
    command = sys.argv[1:] if argv is None else argv
    if command and command[0] == "agent":
        from neuromast.agent.cli import main as agent_main

        return agent_main(command[1:])
    if command and command[0] == "fleet":
        from neuromast.fleet.cli import main as fleet_main

        return fleet_main(command[1:])
    if command and command[0] == "sim":
        os.execv(sys.executable, python_module("neuromast.sim.cli", *command[1:]))

    from neuromast.sim.cli import add_fixtures

    parser = argparse.ArgumentParser(prog="neuromast", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="serve MCP over stdio, or Streamable HTTP")
    serve.add_argument("--sim", action="store_true", help="serve the simulated plant")
    serve.add_argument("--home", type=Path, help="the simulator's records; ~/.neuromast/sim")
    serve.add_argument("--act", action="store_true", help="use the act grant, not the read grant")
    serve.add_argument("--authority-socket", type=Path, help="external authority socket for --sim")
    serve.add_argument("--authority-user", help="dedicated authority OS account for --sim")
    serve.add_argument(
        "--http",
        metavar="HOST:PORT",
        help="serve Streamable HTTP on loopback; Python clients use Options(url=...)",
    )
    serve.add_argument("--gateway", metavar="MODULE:FACTORY", help="local gateway factory")
    serve.add_argument(
        "--token-file",
        type=Path,
        action="append",
        help="file with an owner-issued token; repeat with --http to serve each token's grant",
    )
    serve.add_argument("--no-channel", action="store_true", help="disable Claude Code channel push")
    attach = serve.add_mutually_exclusive_group()
    attach.add_argument(
        "--fleet-demo", action="store_true", help="add a temporary simulated fleet to --sim"
    )
    attach.add_argument("--fleet-home", type=Path, help="attach a private fleet to a stdio gateway")
    serve.add_argument(
        "--fleet-access",
        choices=("read", "propose", "operate"),
        help="maximum attached fleet access, defaults to read. Writes also need build scope",
    )
    add_fixtures(serve)
    commands.add_parser("sim", help="start the simulated plant")
    commands.add_parser("agent", help="connect an agent and receive resumable wake notices")
    commands.add_parser("fleet", help="program, deploy and run a local edge fleet")
    pair = commands.add_parser("pair", help="pair a simulated plant or discover a serial candidate")
    pair.add_argument("--target", default="sim", help="sim or serial:/dev/...")
    pair.add_argument(
        "--state", type=Path, help="create a private state file for the simulated plant"
    )
    doctor = commands.add_parser("doctor", help="check the local environment and a device route")
    _route_args(doctor)
    doctor.add_argument("--url", help="inspect the camera inventory of a loopback MCP server")
    doctor.add_argument("--token-file", type=Path, help="bearer token file for --url")
    conformance = commands.add_parser("conformance", help="check the draft device contract")
    run = conformance.add_subparsers(dest="action", required=True).add_parser("run")
    _route_args(run)
    run.add_argument("--vectors", type=Path, default=DEFAULT_VECTORS, help="v0.5 vector directory")
    run.add_argument("--rules", action="store_true", help="print the device rule map and counts")
    run.add_argument(
        "--json", metavar="PATH", help="create a JSON report file, or use - for stdout"
    )
    run.add_argument(
        "--evidence-grade",
        choices=("simulated", "bench-measured", "witnessed"),
        default="simulated",
        help="caller-declared grade for external route checks",
    )
    run.add_argument("--evidence-reference", help="reference to the measurement or witness record")
    args = parser.parse_args(command)
    try:
        match args.command:
            case "serve":
                return _serve(args)
            case "pair":
                return _pair(args)
            case "doctor":
                return _doctor(args)
            case "conformance":
                return _conformance(args)
            case _:
                return 2
    except (*_EXPECTED, ExceptionGroup) as error:
        for message in dict.fromkeys(_diagnostic(args.command, e) for e in _causes(error)):
            print(f"neuromast {args.command}: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
