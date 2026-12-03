"""Run the NOS-0.1 sealed onboarding bench and scorer."""

import argparse
import json
import signal
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

import anyio

from neuromast.client import Options
from neuromast.mcp.streamable import loopback_address

from .fixture import read_truth, seal, task
from .report import SCHEMA, Record, load_report
from .score import CELL_FIELDS, cell_of, score
from .world import world


async def _serve(sealed: Path, host: str, port: int, trace: Path) -> None:
    stop = anyio.Event()

    async def stop_on_signal() -> None:
        with anyio.open_signal_receiver(signal.SIGINT, signal.SIGTERM) as signals:
            async for _ in signals:
                stop.set()
                return

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(stop_on_signal)
        await world(sealed, host, port, trace, stop=stop)
        tasks.cancel_scope.cancel()


def _entry(directory: Path, score_file: str) -> Record:
    scored = directory / score_file
    if scored.is_file():
        return json.loads(scored.read_text())
    profile: Record = json.loads((directory / "profile.json").read_text())
    status = "PLANNED"
    if (directory / "trace.jsonl").exists():
        status = "INVALID"
    elif profile.get("status") == "BLOCKED" and profile.get("reason"):
        status = "BLOCKED"
    return {"cell": cell_of(profile), "status": status, "reason": profile.get("reason")}


def table(directories: Sequence[Path], score_file: str = "score.json") -> str:
    cells: dict[tuple[str, ...], list[tuple[str, Record]]] = defaultdict(list)
    for directory in sorted(set(directories)):
        row = _entry(directory, score_file)
        key = tuple(str(row["cell"].get(name, "")) for name in CELL_FIELDS)
        if not all(key):
            raise ValueError(f"{directory} has no complete cell in its profile or score")
        cells[key].append((directory.name, row))
    lines = [
        "| Role | Route | Model | Fidelity | Warmth | "
        "Planned | Blocked | Attempted | Valid | Pass | Per-run scores |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    smoke: list[str] = []
    reasons: list[str] = []
    for key, runs in sorted(cells.items()):
        blocked = sum(row.get("status") == "BLOCKED" for _, row in runs)
        attempted = sum(row.get("status") not in ("BLOCKED", "PLANNED") for _, row in runs)
        valid = sum(row.get("status") == "valid" for _, row in runs)
        passes = sum(row.get("pass") is True and row.get("status") == "valid" for _, row in runs)
        details: list[str] = []
        for ident, row in runs:
            status = row["status"]
            total = row.get("total")
            if total is not None:
                sub = row.get("subscores", {})
                scores = "/".join(str(sub.get(prefix, "-")) for prefix in ("O", "E", "R", "C"))
                status = f"{total}/100 ({scores}, {status})"
            elif row.get("reason"):
                status = f"{status} ({row['reason']})"
            details.append(f"{ident}: {status}".replace("|", r"\|"))
            deductions = [
                f"- {name} ({item['points']}/{item['maximum']}) — {item['reason']}"
                for name, item in sorted(row.get("item_details", {}).items())
                if item["points"] != item["maximum"]
            ]
            report_errors = [
                f"- `{error['path'] or '/'}` — {' '.join(error['message'].split())}"
                for error in row.get("report_errors", [])
            ]
            if deductions or report_errors:
                reasons.extend(
                    [f"#### {' / '.join(key)} · {ident}", "", *deductions, *report_errors, ""]
                )
        pass_count = f"{passes} of {valid} ({passes / valid:.0%})" if valid else "0"
        lines.append(
            "| "
            + " | ".join(
                [
                    *key,
                    str(len(runs)),
                    str(blocked),
                    str(attempted),
                    str(valid),
                    pass_count,
                    "<br>".join(details),
                ]
            )
            + " |"
        )
        if attempted < 20:
            smoke.append(f"- {' / '.join(key)}: smoke, not reliability.")
    return "\n".join([*lines, "", *reasons, *smoke])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.onboarding", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    seal_args = commands.add_parser("seal", help="write the operator-only truth and print its hash")
    seal_args.add_argument("--seed", type=int, required=True)
    seal_args.add_argument("--set", choices=("dev", "holdout"), required=True)
    seal_args.add_argument("--out", type=Path, required=True)

    world_args = commands.add_parser("world", help="serve the read-only simulated bench")
    world_args.add_argument("--sealed", type=Path, required=True)
    world_args.add_argument("--http", required=True, metavar="127.0.0.1:PORT")
    world_args.add_argument("--trace", type=Path, required=True)

    task_args = commands.add_parser("task", help="print the cold-agent task")
    task_args.add_argument("--sealed", type=Path, required=True)
    task_args.add_argument("--url", required=True)
    task_args.add_argument("--schema-out", type=Path, help="copy the public schema to this path")

    validate_args = commands.add_parser("validate", help="validate a report without sealed truth")
    validate_args.add_argument("--report", type=Path, required=True)

    score_args = commands.add_parser("score", help="score one run directory's evidence")
    score_args.add_argument("--sealed", type=Path, required=True)
    score_args.add_argument("--trace", type=Path, required=True)
    score_args.add_argument("--report", type=Path, required=True)
    score_args.add_argument("--assists", type=int)
    score_args.add_argument("--clarity", type=Path)
    score_args.add_argument("--out", type=Path, required=True)

    table_args = commands.add_parser("table", help="summarize runs by cell")
    table_args.add_argument("directories", nargs="+", type=Path)
    table_args.add_argument("--score-file", default="score.json", help="score filename in each run")
    args = parser.parse_args(argv)
    try:
        match args.command:
            case "seal":
                print(seal(args.seed, args.set, args.out))
            case "world":
                host, port = loopback_address(args.http)
                anyio.run(_serve, args.sealed, host, port, args.trace)
            case "task":
                truth, _ = read_truth(args.sealed)
                prompt = task(truth, Options(url=args.url).endpoint())
                if args.schema_out is not None:
                    if args.schema_out.resolve().is_relative_to(args.sealed.resolve()):
                        raise ValueError("keep the report schema outside the sealed directory")
                    args.schema_out.write_bytes(SCHEMA.read_bytes())
                print(prompt, end="")
            case "validate":
                _, changes, errors = load_report(args.report)
                for change in changes:
                    print(f"Normalized {change['path'] or '/'} ({change['operation']}).")
                for error in errors:
                    print(f"{error['path'] or '/'}: {error['message']}", file=sys.stderr)
                print("INVALID" if errors else "VALID")
                return int(bool(errors))
            case "score":
                if args.assists is not None and args.assists < 0:
                    raise ValueError("--assists must be nonnegative")
                if args.out.resolve().is_relative_to(args.sealed.resolve()):
                    raise ValueError("keep the score outside the sealed directory")
                for source in (args.trace, args.report, args.clarity):
                    if source is not None and source.resolve() == args.out.resolve():
                        raise ValueError("give the score its own output file")
                result = score(args.sealed, args.trace, args.report, args.assists, args.clarity)
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
                print(
                    f"{result['status']}: {result['total']}/100"
                    if result["total"] is not None
                    else result["status"]
                )
            case "table":
                print(table(args.directories, args.score_file))
            case _:
                return 2
    except (OSError, ValueError, KeyError, ExceptionGroup) as error:
        print(f"onboarding {args.command}: {error}", file=sys.stderr)
        if isinstance(error, ExceptionGroup):
            for cause in error.exceptions:
                print(f"  {cause}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
