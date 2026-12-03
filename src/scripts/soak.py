"""Scripted soak of the simulated MCP server and its authority and node subprocesses."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import anyio

from neuromast import Client, Options, Refusal

TERMINAL = {"completed", "cancelled", "failed", "safe", "refused", "checked"}
RSS_ALLOWANCE_KIB = 64 * 1024
FD_ALLOWANCE = 8
SAMPLE_INTERVAL_S = 5
# The wrapper publishes the PID, then becomes the exact simulator command from Options.
PUBLISH_PID = (
    "import os,sys; from pathlib import Path; "
    "Path(sys.argv[1]).write_text(str(os.getpid())); os.execv(sys.executable, sys.argv[2:])"
)


@dataclass(frozen=True)
class Phase:
    share: float
    soil: int | Literal["open"]
    drop_reply: bool = False


PHASES = (Phase(0.08, 28000), Phase(0.08, "open", True), Phase(0.84, 28000))


def require(condition: bool, problem: str) -> None:
    if not condition:
        raise RuntimeError(problem)


def journal_rows(
    home: Path, after: int, kinds: tuple[str, ...]
) -> Iterator[tuple[int, str, str, dict[str, Any]]]:
    with closing(sqlite3.connect(f"{(home / 'journal.db').as_uri()}?mode=ro", uri=True)) as db:
        marks = ",".join("?" for _ in kinds)
        for rev, kind, key, body in db.execute(
            f"SELECT rev, kind, key, body FROM journal WHERE rev > ? AND kind IN ({marks}) "
            "ORDER BY rev",
            (after, *kinds),
        ):
            yield rev, kind, key, json.loads(body)


def journal_head(home: Path) -> int:
    path = home / "journal.db"
    if not path.exists():
        return 0
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        return int(db.execute("SELECT COALESCE(MAX(rev), 0) FROM journal").fetchone()[0])


def audit_commands(home: Path, commands: set[str]) -> Counter[str]:
    outcomes: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    for _, kind, cmd, body in journal_rows(home, 0, ("receipt", "dry_run", "outcome", "command")):
        if cmd not in commands or kind == "command":
            continue
        if "refused" in body:
            require(bool(body["refused"].get("reason")), f"{cmd} has a refusal without a reason")
            outcomes[cmd].append(("refused", True))
        elif kind == "dry_run":
            outcomes[cmd].append(("checked", True))
        else:
            outcome = body["outcome"]
            reason = (
                outcome.get("why") or outcome.get("reason") or body.get("health", {}).get("why")
            )
            outcomes[cmd].append((outcome["state"], bool(reason)))

    count: Counter[str] = Counter()
    for cmd in sorted(commands):
        history = outcomes[cmd]
        require(bool(history), f"{cmd} has no journalled outcome")
        latest, reason = history[-1]
        finals = [state for state, _ in history if state in TERMINAL]
        if latest == "unknown":
            require(
                reason and not finals, f"{cmd} ended unknown without a reason or after settlement"
            )
        else:
            require(finals == [latest], f"{cmd} needs exactly one final outcome, got {history}")
        count[latest] += 1
    return count


def audit_lost_soil(home: Path, after: int) -> int:
    facts = [
        body
        for _, _, _, body in journal_rows(home, after, ("fact",))
        if body.get("fact") == "soil_raw"
    ]
    require(bool(facts), "no soil facts were journalled after simulated source loss")
    for fact in facts:
        require(fact.get("state") != "fresh", "journal reports fresh soil after simulated loss")
    return len(facts)


def darwin_process_tree(root: int) -> tuple[int, int]:
    # libproc exposes the process table and task counters without a setuid executable.
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    lib.proc_listchildpids.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    lib.proc_pidinfo.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    pending = [root]
    rss_bytes = fds = 0
    while pending:
        pid = pending.pop()
        children = (ctypes.c_int * 128)()
        count = lib.proc_listchildpids(pid, children, ctypes.sizeof(children))
        require(0 <= count < len(children), "cannot enumerate simulated child processes")
        pending.extend(children[:count])

        # PROC_PIDTASKINFO starts with uint64 virtual bytes and resident bytes.
        info = (ctypes.c_uint64 * 12)()
        size = lib.proc_pidinfo(pid, 4, 0, info, ctypes.sizeof(info))
        require(size == ctypes.sizeof(info), "cannot read simulated task info")
        rss_bytes += info[1]

        # PROC_PIDLISTFDS returns pairs of descriptor and descriptor type.
        entries = (ctypes.c_uint64 * 4096)()
        size = lib.proc_pidinfo(pid, 1, 0, entries, ctypes.sizeof(entries))
        require(0 < size < ctypes.sizeof(entries), "cannot read simulated descriptor count")
        fds += size // ctypes.sizeof(ctypes.c_uint64)
    return rss_bytes // 1024, fds


def process_tree(root: int) -> tuple[int, int]:
    if sys.platform == "darwin":
        return darwin_process_tree(root)
    output = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="], text=True, timeout=5)
    processes = [tuple(map(int, line.split())) for line in output.splitlines()]
    tree = {root}
    while children := {pid for pid, parent, _ in processes if parent in tree and pid not in tree}:
        tree.update(children)
    rss = sum(kib for pid, _, kib in processes if pid in tree)
    require(rss > 0, "simulated server process vanished during resource sampling")
    return rss, sum(len(list(Path(f"/proc/{pid}/fd").iterdir())) for pid in tree)


def server_options(home: Path, pid_file: Path, phase: Phase) -> Options:
    command = Options(
        home=home, act=True, soil=phase.soil, lose_reply=int(phase.drop_reply), tick_ms=60000
    ).command()
    return Options(server=[sys.executable, "-c", PUBLISH_PID, str(pid_file), *command])


async def read_soil(client: Client, phase: Phase) -> None:
    facts = await client.observe()
    soil = next((fact for fact in facts if fact["fact"] == "soil_raw"), None)
    if soil is None or soil.get("simulated") is not True:
        raise RuntimeError("snapshot is missing a simulated soil fact")
    if phase.soil == "open":
        require(soil["state"] != "fresh" and soil["value"] is None, "fresh soil after source loss")
    else:
        require(
            soil["state"] == "fresh" and soil["value"] == phase.soil, "working soil read failed"
        )


async def workload(home: Path, minutes: float, seed: int) -> str:
    rng = random.Random(seed)
    started = time.monotonic()
    counts: Counter[str] = Counter()
    commands: set[str] = set()
    last_cmd: str | None = None
    lost_facts = 0
    duration_share = 0.0
    samples: list[tuple[int, int]] = []
    for phase in PHASES:
        duration_share += phase.share
        until = started + minutes * 60 * duration_share
        head = journal_head(home)
        pid_file = home.with_suffix(".pid")
        async with Client(server_options(home, pid_file, phase)) as client:
            card = await client.describe()
            things = card.get("things")
            if (
                card.get("simulated") is not True
                or not isinstance(things, list)
                or len(things) != 1
            ):
                raise RuntimeError("soak requires exactly one simulated thing")
            thing = things[0]
            if not isinstance(thing, dict):
                raise RuntimeError("malformed simulated thing card")
            ident = str(thing["id"])
            lamp = f"{ident}/lamp"
            pid = int(pid_file.read_text())

            if last_cmd is not None:
                prior = await client.command(last_cmd)
                require(
                    isinstance(prior, dict) and prior.get("cmd") == last_cmd, "lost stop receipt"
                )
                counts["restart"] += 1

            await read_soil(client, phase)
            counts["read"] += 1
            cmd = f"soak-{len(commands)}"
            commands.add(cmd)
            dry = await client.request(lamp, {"for_ms": 100}, dry_run=True, cmd=cmd)
            if phase.drop_reply:
                require(isinstance(dry, Refusal) and dry.field == "reply", "lost reply was masked")
                counts["lost_reply"] += 1
            else:
                require(isinstance(dry, dict) and dry.get("dry") is True, "valid dry run failed")
                counts["dry_run"] += 1

            phase_samples = [process_tree(pid)]
            next_sample = time.monotonic() + SAMPLE_INTERVAL_S
            while time.monotonic() < until:
                action = rng.choices(("read", "dry_run", "refusal", "stop"), (5, 3, 2, 1))[0]
                if action == "read":
                    await read_soil(client, phase)
                else:
                    cmd = f"soak-{len(commands)}"
                    commands.add(cmd)
                    if action == "stop":
                        stop = await client.stop(f"{ident}/glow", cmd)
                        require(
                            isinstance(stop, dict) and stop.get("state") == "safe", "stop failed"
                        )
                    elif action == "dry_run":
                        result = await client.request(
                            lamp, {"for_ms": rng.randint(1, 500)}, dry_run=True, cmd=cmd
                        )
                        require(
                            isinstance(result, dict) and result.get("dry") is True, "dry run failed"
                        )
                    else:
                        refused = await client.request(lamp, {"for_ms": 900}, dry_run=True, cmd=cmd)
                        require(
                            isinstance(refused, Refusal) and refused.reason == "out_of_range",
                            "expected range refusal",
                        )
                counts[action] += 1
                if time.monotonic() >= next_sample:
                    phase_samples.append(process_tree(pid))
                    next_sample = time.monotonic() + SAMPLE_INTERVAL_S
                await anyio.sleep(max(0, min(0.25, until - time.monotonic())))

            last_cmd = f"soak-{len(commands)}"
            commands.add(last_cmd)
            stopped = await client.stop(f"{ident}/glow", last_cmd)
            require(
                isinstance(stopped, dict) and stopped.get("state") == "safe", "final stop failed"
            )
            counts["stop"] += 1
            phase_samples.append(process_tree(pid))

        if phase.soil == "open":
            lost_facts += audit_lost_soil(home, head)
        samples.extend(phase_samples)
        baseline_rss, baseline_fds = phase_samples[0]
        require(
            max(rss for rss, _ in phase_samples) - baseline_rss <= RSS_ALLOWANCE_KIB,
            "simulated process tree exceeded its RSS growth allowance",
        )
        require(
            max(fds for _, fds in phase_samples) - baseline_fds <= FD_ALLOWANCE,
            "simulated process tree exceeded its open-file growth allowance",
        )

    outcomes = audit_commands(home, commands)
    rss, fds = zip(*samples, strict=True)
    return (
        f"{time.monotonic() - started:.1f}s seed={seed} "
        + " ".join(f"{key}={value}" for key, value in sorted(counts.items()))
        + f" commands={len(commands)} "
        + " ".join(f"journal_{key}={value}" for key, value in sorted(outcomes.items()))
        + f" lost_soil_facts={lost_facts} samples={len(samples)} "
        + f"RSS_KiB={min(rss)}..{max(rss)} open_files={min(fds)}..{max(fds)}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--minutes", type=float, default=10, help="simulated soak length in minutes"
    )
    parser.add_argument("--seed", type=int, default=21705, help="scripted workload seed")
    args = parser.parse_args()
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        parser.error("--minutes must be positive and finite")

    try:
        with tempfile.TemporaryDirectory(prefix="nm-soak-") as folder:
            result = anyio.run(workload, Path(folder) / "site", args.minutes, args.seed)
    except Exception as error:
        print(f"soak FAIL (simulated) {type(error).__name__}: {error}")
        return 1
    print(f"soak PASS (simulated) {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
