"""Connect an agent, deliver a wake or run a bounded owner-approved turn."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .inbox import Inbox


def agent_parser() -> argparse.ArgumentParser:
    from .profiles import HOSTS

    parser = argparse.ArgumentParser(prog="neuromast agent", description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("setup", help="print host settings without installing or connecting")
    setup.add_argument("host", choices=HOSTS, help="host profile, or mcp for generic stdio")
    setup.add_argument("--home", type=Path, help="existing local fleet, defaults to simulation")
    setup.add_argument("--url", help="authenticated HTTPS MCP endpoint for Dots")
    setup.add_argument(
        "--access",
        choices=("read", "propose", "operate"),
        default="read",
        help="fleet ceiling, defaults to read",
    )
    setup.add_argument("--supervise", action="store_true", help="run the sole fleet watcher")
    setup.add_argument(
        "--format",
        choices=("json", "config"),
        default="json",
        help="include instructions by default, or emit only settings",
    )
    local = [host for host in HOSTS if host != "dots"]
    demo = actions.add_parser("demo", help="simulate a deployment, lost wake and agent reconnect")
    demo.add_argument("host", choices=local, nargs="?", default="mcp", help="local MCP profile")
    check = actions.add_parser("check", help="test a read-only fleet profile over local MCP")
    check.add_argument("host", choices=local, help="local MCP profile")
    check.add_argument("--home", required=True, type=Path, help="existing local fleet")
    wait = actions.add_parser("wait", help="wait for one delivery, replay pending before new work")
    run = actions.add_parser("run", help="run an owner-pinned turn for each wake, one by default")
    for source in (wait, run):
        target = source.add_mutually_exclusive_group(required=True)
        target.add_argument(
            "--home", type=Path, help="local fleet, watch health and revision changes"
        )
        target.add_argument(
            "--sim-home", type=Path, help="dedicated simulation, poll gateway notes"
        )
        target.add_argument("--url", help="running loopback HTTP gateway with MCP Events")
        source.add_argument("--token-file", type=Path, help="owner-only observe token for --url")
        source.add_argument(
            "--step", help="include a boolean fleet condition and loss of freshness"
        )
        source.add_argument("--interval", type=int, help="seconds between fleet checks, 1 to 3600")
        source.add_argument(
            "--once", action="store_true", help="check once and return, even when idle"
        )
    wait.add_argument(
        "--receiver",
        nargs=2,
        metavar=("EXECUTABLE", "SHA256"),
        help="offer JSON to a pinned owner program and require an exact acceptance",
    )
    run.add_argument(
        "--runner",
        required=True,
        nargs=2,
        metavar=("EXECUTABLE", "SHA256"),
        help="owner program that confirms a completed turn with the wake ID",
    )
    run.add_argument("--timeout", type=int, default=120, help="seconds per turn, 1 to 900")
    run.add_argument("--turns", type=int, default=1, help="stop after 1 to 64 completed turns")
    run.add_argument(
        "--cooldown", type=int, default=30, help="minimum seconds between turns, 1 to 3600"
    )
    receipt = actions.add_parser("receipt", help="read the latest durable turn outcome offline")
    resolve = actions.add_parser(
        "resolve", help="settle an unconfirmed turn after local inspection"
    )
    resolve.add_argument("id", help="exact ID of the unconfirmed turn")
    resolve.add_argument(
        "outcome",
        choices=("owner_confirmed", "abandoned"),
        help="owner decision without repeating a turn",
    )
    pending = actions.add_parser("pending", help="read an outstanding delivery offline")
    ack = actions.add_parser("ack", help="confirm host acceptance of one matching delivery ID")
    ack.add_argument("id", help="outstanding wake ID, never a device command")
    for child in (wait, pending, ack, run, receipt, resolve):
        child.add_argument(
            "--state",
            required=True,
            type=Path,
            help="private inbox directory for one consumer and source",
        )
    return parser


def _run(args: argparse.Namespace) -> Any:
    if args.action == "setup":
        from .profiles import setup

        result = setup(args.host, args.home, args.access, args.supervise, args.url)
        return result["config"] if args.format == "config" else result

    if args.action in ("demo", "check"):
        import asyncio

        from .demo import check, demo

        return asyncio.run(
            demo(args.host) if args.action == "demo" else check(args.host, args.home)
        )

    from .inbox import locked, turn_snapshot

    if args.action == "receipt":
        turn, staged_id = turn_snapshot(args.state)
        report: dict[str, Any] = {"receipt": turn.model_dump() if turn else None}
        if staged_id is not None:
            report["staged_id"] = staged_id
        return report
    if args.action in ("wait", "run"):
        source_home = args.home or args.sim_home
        if source_home and args.state.resolve() == source_home.resolve():
            raise ValueError("choose a separate inbox directory for this source")
    with locked(args.state) as inbox:
        if args.action in ("wait", "pending", "ack"):
            inbox.require_queue()
        if args.action == "pending":
            return {"pending": inbox.pending.model_dump() if inbox.pending else None}
        if args.action == "ack":
            return inbox.ack(args.id)
        if args.action == "resolve":
            return {"receipt": inbox.finish(args.id, args.outcome).model_dump()}
        inbox.require_settled()
        if args.action == "run":
            from .turns import serve

            return serve(
                inbox,
                lambda: _poll(args, inbox, None),
                args.runner,
                timeout=args.timeout,
                turns=args.turns,
                cooldown=args.cooldown,
                once=args.once,
            )
        return _poll(args, inbox, args.receiver)


def _poll(args: argparse.Namespace, inbox: "Inbox", receiver: list[str] | None) -> dict[str, Any]:
    from .wait import wait_fleet, wait_notes

    if (args.url is None) != (args.token_file is None):
        raise ValueError("use --url and --token-file together")
    if args.home is not None:
        if args.interval is not None and not 1 <= args.interval <= 3600:
            raise ValueError("choose --interval from 1 to 3600 seconds")
        return wait_fleet(inbox, args.home, args.step, args.once, receiver, args.interval or 2)
    if args.step is not None or args.interval is not None:
        raise ValueError("--step and --interval require --home")
    import asyncio

    from neuromast.client import Options
    from neuromast.wiring import read_token

    token = read_token(args.token_file) if args.url is not None else None
    options = Options(home=args.sim_home, url=args.url, token=token, timeout_s=90)
    return asyncio.run(wait_notes(inbox, options, args.once, receiver))


def main(argv: list[str] | None = None) -> int:
    args = agent_parser().parse_args(argv)
    try:
        result = _run(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error):
        print(
            json.dumps({"error": "check private paths, permissions and site availability"}),
            file=sys.stderr,
        )
        return 1
    except ValueError as exc:
        print(
            json.dumps({"error": str(exc) if type(exc) is ValueError else "invalid input"}),
            file=sys.stderr,
        )
        return 1
    print(result if isinstance(result, str) else json.dumps(result, separators=(",", ":")))
    return 0
