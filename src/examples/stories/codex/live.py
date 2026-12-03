"""Run a real Codex agent against the simulator with the read grant, and check what it did.

Run it from `src/`: `uv run python examples/stories/codex/live.py [stdio|http]`. It needs the Codex
CLI, an account and the network, so the gate never runs it; without the CLI or a sign-in it prints
`skip:` and exits 0. The full Codex transcript stays in `.venv/codex-live/`, which git ignores.
Only the masked summary is compared with `live.txt`. The plant is simulated; no board is touched.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SRC = HERE.parents[2]
PLACEHOLDER = "/path/to/neuromast/src"
MODEL = "gpt-6.2-sol"
READ = {"nm_describe", "nm_observe"}


def skip_reason() -> str | None:
    """Why the live run cannot happen here, or None when Codex and a sign-in are present."""
    if shutil.which("codex") is None:
        return "the codex CLI is not on PATH"
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    keys = ("OPENAI_API_KEY", "CODEX_API_KEY")
    if not (codex_home / "auth.json").is_file() and not any(os.environ.get(k) for k in keys):
        return f"no Codex sign-in in {codex_home} and no API key in the environment"
    return None


def overrides(name: str, changes: dict[str, Any]) -> list[str]:
    """`-c` flags for one config file's `[mcp_servers.neuromast]` table, with `changes` applied."""
    table = tomllib.loads((HERE / name).read_text())["mcp_servers"]["neuromast"] | changes
    flags: list[str] = []
    for key, value in table.items():
        flags += ["-c", f"mcp_servers.neuromast.{key}={json.dumps(value)}"]
    return flags


def codex(flags: list[str], work: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """One `codex exec` turn: the user's config ignored, read-only sandbox, JSON events out."""
    command = ["codex", "exec", "--ignore-user-config", "--skip-git-repo-check", "--ephemeral"]
    command += ["-s", "read-only", "-m", MODEL, "--json", "-C", str(work), *flags]
    command.append((HERE / "prompt.txt").read_text())
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        timeout=600,
        check=False,
    )


def run_stdio(out: Path) -> subprocess.CompletedProcess[str]:
    table = tomllib.loads((HERE / "stdio.toml").read_text())["mcp_servers"]["neuromast"]
    args = [str(SRC) if word == PLACEHOLDER else word for word in table["args"]]
    flags = overrides("stdio.toml", {"args": [*args, "--home", str(out / "sim")]})
    return codex(flags, out / "work", dict(os.environ))


def run_http(out: Path) -> subprocess.CompletedProcess[str]:
    serve = [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(out / "sim")]
    serve += ["--http", "127.0.0.1:0", "--no-channel"]
    with (out / "server.err").open("w+") as log:
        server = subprocess.Popen(serve, cwd=SRC, stderr=log, stdout=subprocess.DEVNULL)
        try:
            url = served_url(out / "server.err", server)
            variable = tomllib.loads((HERE / "http.toml").read_text())["mcp_servers"]["neuromast"][
                "bearer_token_env_var"
            ]
            env = os.environ | {variable: (out / "sim" / "read.token").read_text().strip()}
            return codex(overrides("http.toml", {"url": url}), out / "work", env)
        finally:
            server.terminate()
            server.wait(timeout=10)


def served_url(log: Path, server: subprocess.Popen[bytes]) -> str:
    """Wait for the URL that `serve --http` prints on stderr."""
    for _ in range(600):
        for line in log.read_text().splitlines():
            if "Streamable HTTP on " in line:
                return line.rpartition(" ")[2]
        if server.poll() is not None:
            raise RuntimeError(f"the server exited: {log.read_text()}")
        time.sleep(0.1)
    raise TimeoutError("the server printed no URL")


def summary(transport: str, events: list[dict[str, Any]]) -> list[str]:
    """The masked, deterministic summary of one run, after checking what Codex did."""
    items = [e["item"] for e in events if e.get("type") == "item.completed"]
    calls = [item for item in items if item["type"] == "mcp_tool_call"]
    commands = [item["command"] for item in items if item["type"] == "command_execution"]
    replies = [item["text"] for item in items if item["type"] == "agent_message"]
    assert calls, "Codex made no MCP call"
    assert {call["server"] for call in calls} == {"neuromast"}
    called = {call["tool"] for call in calls}
    assert called <= READ, f"Codex reached a tool outside the read grant: {called - READ}"
    assert called == READ, f"Codex did not call both read tools: {called}"
    failed = [call["tool"] for call in calls if call.get("error") or call["status"] != "completed"]
    assert not failed, f"MCP calls failed: {failed}"
    assert all("date" in command for command in commands), f"unexpected shell: {commands}"
    final = replies[-1]
    for word in ("soil_raw", "button", "SIMULATED"):
        assert word in final, f"the final reply does not mention {word}"
    assert "stop" in final.lower() or "write" in final.lower(), "the reply skips the write"
    return [
        f"codex {transport}: called {' '.join(sorted(called))}, each completed",
        f"codex {transport}: no write tool reached; the read grant lists only the read tools",
        f"codex {transport}: reply names soil_raw and button, reports the write, says SIMULATED",
    ]


def main(transports: list[str]) -> None:
    reason = skip_reason()
    if reason:
        print(f"skip: {reason}")
        return
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    root = SRC / ".venv" / "codex-live" / stamp
    lines: list[str] = []
    for transport in transports:
        out = root / transport
        (out / "work").mkdir(parents=True)
        done = run_stdio(out) if transport == "stdio" else run_http(out)
        (out / "events.jsonl").write_text(done.stdout)
        (out / "codex.err").write_text(done.stderr)
        assert done.returncode == 0, f"codex exited {done.returncode}: {done.stderr[-2000:]}"
        events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        lines += summary(transport, events)
        items = [event.get("item", {}) for event in events]
        replies = [item["text"] for item in items if item.get("type") == "agent_message"]
        (out / "reply.md").write_text(replies[-1] + "\n")
        print(f"transcript: {out / 'events.jsonl'}", file=sys.stderr)
    expected = (HERE / "live.txt").read_text().splitlines()
    wanted = [line for line in expected if line.split(":")[0].split()[-1] in transports]
    print("\n".join(lines))
    assert lines == wanted, "the summary differs from live.txt"


if __name__ == "__main__":
    chosen = sys.argv[1:] or ["stdio", "http"]
    assert set(chosen) <= {"stdio", "http"}, "choose stdio, http or both"
    main(chosen)
