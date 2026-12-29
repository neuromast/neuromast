"""Compile, deploy and supervise a local edge fleet."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
import time
from contextlib import suppress
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from neuromast.gateway.times import parse_iso, system_clock

from .commission_args import configure
from .config import connection

if TYPE_CHECKING:
    from .runtime import Fleet
    from .schema import Obj


def fleet_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="neuromast fleet", description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path.home() / ".neuromast" / "fleet",
        help="private state directory for one site",
    )
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("demo", help="run the complete simulated sensor graph in a temporary home")
    commands.add_parser("discover", help="list host capabilities and unopened serial candidates")
    configure(
        commands.add_parser("commission", help="preview or stage a site from selected inputs")
    )
    chip = commands.add_parser(
        "gpio-info", help="inspect Linux GPIO metadata without claiming lines"
    )
    chip.add_argument("--chip", required=True, help="GPIO character device under /dev")
    probe = commands.add_parser(
        "identify", help="interrupt an idle MicroPython REPL and read its UID"
    )
    probe.add_argument("--port", required=True, help="absolute serial device path under /dev")
    models = commands.add_parser("models", help="list local Ollama tags and digests")
    models.add_argument(
        "--port", type=int, default=11434, help="loopback Ollama port, default 11434"
    )
    init = commands.add_parser("init", help="create a private installation without overwriting one")
    mode = init.add_mutually_exclusive_group(required=True)
    mode.add_argument("--site", type=Path, help="owner inventory JSON")
    mode.add_argument("--demo", action="store_true", help="use simulated sensors")
    commands.add_parser("inventory", help="show registered device capabilities")
    schema = commands.add_parser("schema", help="print a JSON schema for editors or clients")
    schema.add_argument("document", choices=("site", "program"), help="document to describe")
    plan = commands.add_parser(
        "plan", help="validate and stage a program without touching hardware"
    )
    plan.add_argument("file", type=Path, help="program JSON, or - for stdin")
    replay = commands.add_parser("replay", help="run the staged graph offline with scripted inputs")
    replay.add_argument("revision", help="full sha256 revision from plan")
    replay.add_argument("file", type=Path, help="JSON object of read step values, or - for stdin")
    for key, description in {
        "preflight": "check dependencies without opening boards, pulling models or executing code",
        "review": "show the owner the bindings, program and exact board code",
        "approve": "owner only, authorize the reviewed revision",
        "revoke": "owner only, revoke a revision and disable it if active",
        "deploy": "prepare dependencies, test and activate a revision",
        "run": "run one new cycle of the active revision",
        "rollback": "retest and restore the previous revision",
    }.items():
        command = commands.add_parser(key, help=description)
        command.add_argument("revision", help="full sha256 revision from plan or status")
        if key in ("deploy", "run", "rollback"):
            command.add_argument(
                "--if-state", help="require this state_id, return a receipt on an exact retry"
            )
    commands.add_parser("stop", help="disable subsequent cycles until another deployment")
    acknowledge = commands.add_parser(
        "acknowledge", help="owner only, close an unknown outcome after checking the devices"
    )
    acknowledge.add_argument("operation", help="the unconfirmed operation ID from status")
    status = commands.add_parser(
        "status", help="show deployment and last run with current freshness"
    )
    status.add_argument("--since", help="send the previous view for a compact unchanged reply")
    commands.add_parser("show", help="show readings and the next step as a short text report")
    snapshot = commands.add_parser(
        "snapshot", help="export only selected facts from a running revision for a peer"
    )
    snapshot.add_argument("revision", help="full approved sha256 revision active on this host")
    snapshot.add_argument("steps", nargs="+", help="exact step names to share")
    history = commands.add_parser("history", help="show recent operations and historical facts")
    history.add_argument("--limit", type=int, default=10, help="event count, 1 to 50, default 10")
    report = commands.add_parser("report", help="summarize retained results without sensor values")
    report.add_argument("revision", nargs="?", help="default to the active revision")
    seek = history.add_mutually_exclusive_group()
    seek.add_argument("--after", help="resume from a status cursor, oldest first")
    seek.add_argument("--receipt", help="look up one operation by its pre-call state_id")
    commands.add_parser("watch", help="supervise the active revision in the foreground")
    config = commands.add_parser(
        "config", help="print a local MCP configuration or user service without installing it"
    )
    config.add_argument("format", choices=("codex", "mcp", "systemd"), help="output format")
    config.add_argument("--name", help="MCP server name, defaults to neuromast_fleet")
    config.add_argument(
        "--access", choices=("read", "propose", "operate"), help="MCP access, defaults to read"
    )
    config.add_argument(
        "--supervise", action="store_true", help="watch for the lifetime of an operating client"
    )
    serve = commands.add_parser("serve", help="offer local fleet MCP tools over stdio")
    serve.add_argument(
        "--supervise",
        action="store_true",
        help="with --operate, sample approved programs while this connection stays open",
    )
    mode = serve.add_mutually_exclusive_group()
    mode.add_argument("--propose", action="store_true", help="allow plan, preflight and replay")
    mode.add_argument(
        "--operate",
        action="store_true",
        help="allow plan, preflight, replay, deploy, run, rollback and stop",
    )
    return parser


def _read(path: Path) -> Obj:
    from .schema import decode

    if str(path) == "-":
        return decode(sys.stdin.buffer.read(131073))
    with path.open("rb") as stream:
        return decode(stream.read(131073))


def _show(result: Obj) -> None:
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2), flush=True)


def initialize_demo(home: Path, *, run: bool) -> Obj:
    from .runtime import Fleet, initialize
    from .schema import Program, Site

    package = files("neuromast.fleet")
    initialize(home, Site.model_validate_json(package.joinpath("demo-site.json").read_bytes()))
    program = Program.model_validate_json(package.joinpath("demo-program.json").read_bytes())
    with Fleet(home) as fleet:
        plan = fleet.plan(program)
        if not run:
            return plan
        deploy = fleet.deploy(plan["revision"])
        if deploy["outcome"] != "ok":
            return deploy
        return fleet.run(plan["revision"])


def watch(fleet: Fleet, *, finished: threading.Event | None = None) -> None:
    """A single supervisor can follow deployments made from other processes."""
    warned = False
    while finished is None or not finished.is_set():
        status = fleet.status()
        active = bool(status["running"] and status.get("enabled"))
        blocked = active and not status["clock_ready"]
        if blocked and not warned:
            print(
                "Sampling paused because the clock moved backward. "
                "Please synchronize the host clock to resume.",
                file=sys.stderr,
                flush=True,
            )
        warned = blocked
        due = status["next_sample_at"]
        if due is not None and system_clock() >= parse_iso(due):
            # A concurrent stop, deployment, or manual run may have won the race.
            with suppress(ValueError, PermissionError):
                sample = fleet.scheduled(status["active"], status["last_at"])
                if finished is None:  # stdout belongs exclusively to the MCP session
                    _show(sample)
        if finished is None:
            time.sleep(1)
        else:
            finished.wait(1)


def _scheduled(home: Path, finished: threading.Event) -> None:
    from .runtime import Fleet

    # Each thread owns its SQLite connection. The caller holds the supervisor lock.
    with Fleet(home, available=lambda: not finished.is_set()) as fleet:
        watch(fleet, finished=finished)


async def _serve_and_watch(home: Path) -> None:
    import asyncio

    from .server import serve

    finished = threading.Event()
    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(asyncio.to_thread(_scheduled, home, finished))
            try:
                await serve(home, True)
            finally:
                finished.set()
    except* (OSError, ValueError, sqlite3.Error) as failure:
        raise ValueError(
            "supervision failed, check fleet status and the local database"
        ) from failure


def execute(args: argparse.Namespace) -> Obj | None:
    home: Path = args.home
    action: str = args.action
    if action == "discover":
        from . import boards

        return boards.discover()

    from pydantic import TypeAdapter

    from . import commission, gpio, peers
    from .models import Ollama
    from .overview import render
    from .runtime import Fleet, initialize
    from .schema import Chip, Program, Replay, Site

    if action == "demo":
        with TemporaryDirectory() as temp:
            return initialize_demo(Path(temp), run=True)
    if action == "gpio-info":
        return gpio.describe(TypeAdapter(Chip).validate_python(args.chip))
    if action == "identify":
        return commission.identify(args.port)
    if action == "commission":
        return commission.execute(args)
    if action == "models":
        if not 1024 <= args.port <= 65535:
            raise ValueError("expected a loopback port between 1024 and 65535")
        return {"models": Ollama(args.port).tags()}
    if action == "schema":
        return (Site if args.document == "site" else Program).model_json_schema()
    if action == "init":
        if args.demo:
            return initialize_demo(home, run=False)
        initialize(home, Site.model_validate(_read(args.site)))
    with Fleet(home) as fleet:
        if action in ("init", "inventory"):
            return fleet.site().inventory()
        if action == "config":
            fleet.site()
            print(connection(home, args.format, args.name, args.access, args.supervise))
            return None
        if action == "serve":
            import asyncio

            from .server import serve

            if args.supervise:
                if not args.operate:
                    raise ValueError("--supervise needs --operate and an exclusive watcher")
                with fleet.supervisor():
                    asyncio.run(_serve_and_watch(home))
            else:
                asyncio.run(serve(home, args.operate, propose=args.propose))
            return None
        if action == "watch":
            with fleet.supervisor():
                watch(fleet)
            return None
        if action == "show":
            print(render(fleet.status()))
            return None
        if action == "status":
            return fleet.status(args.since)
        if action == "report":
            return fleet.report(args.revision)
        if action == "history":
            if args.after is not None:
                return fleet.changes(args.after, args.limit)
            if args.receipt is not None:
                return fleet.receipt(args.receipt)
            return {"events": fleet.history(args.limit)}
        if action == "snapshot":
            return peers.export(fleet.status(), args.revision, args.steps)
        if action == "replay":
            return fleet.replay(Replay(revision=args.revision, readings=_read(args.file)))
        if action == "plan":
            return fleet.plan(Program.model_validate(_read(args.file)))
        if action in ("approve", "revoke"):
            return fleet.authorize(args.revision, approve=action == "approve")
        if action == "review":
            return fleet.review(args.revision, owner=True)
        if action == "preflight":
            return fleet.preflight(args.revision)
        if action == "stop":
            return fleet.stop()
        if action == "acknowledge":
            return fleet.acknowledge(args.operation)
        return {"deploy": fleet.deploy, "run": fleet.run, "rollback": fleet.rollback}[action](
            args.revision, if_state=args.if_state
        )


def main(argv: list[str]) -> int:
    try:
        args = fleet_parser().parse_args(argv)
        result = execute(args)
        if result is not None:
            if args.action == "snapshot":
                # The fixed SSH command has a 128 KiB UTF-8 budget. Escaping every
                # non-BMP character as two JSON escapes could exceed that budget.
                data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
                sys.stdout.buffer.write(data + b"\n")
                sys.stdout.buffer.flush()
                return 0
            _show(result)
            if (
                result.get("outcome") in ("cancelled", "failed", "degraded", "unknown")
                or result.get("gap") is True
                or result.get("receipt", {}).get("outcome") in ("failed", "cancelled", "degraded")
                or result.get("next") == "resolve_checks"
            ):
                return 1
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, sqlite3.Error) as error:
        from pydantic import ValidationError

        from .schema import explain

        reason = explain(error) if isinstance(error, ValidationError) else str(error)
        print(json.dumps({"error": reason}), file=sys.stderr)
        return 1
