"""Print connection settings for the local owner. Never install them on their behalf."""

import json
import re
import sys
from pathlib import Path


def _quoted(value: str) -> str:
    # With non-printing characters rejected below, these JSON strings are also TOML
    # basic strings and systemd double-quoted arguments, including Unicode paths.
    return json.dumps(value, ensure_ascii=False)


def _unit(command: list[str]) -> str:
    # Unit files have their own specifier and environment substitutions even in quotes.
    start = " ".join(_quoted(arg) for arg in command).replace("%", "%%").replace("$", "$$")
    return f"""[Unit]
Description=Neuromast local sensor and model supervisor

[Service]
Type=simple
ExecStart={start}
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
UMask=0077
StandardOutput=null
StandardError=journal

[Install]
WantedBy=default.target"""


def connection(home: Path, kind: str, name: str | None, access: str | None, supervise: bool) -> str:
    """Use this virtual environment and one absolute site path, independent of the client cwd."""
    # Resolving the Python symlink would escape its virtual environment.
    python = sys.executable
    site = str(home.resolve(strict=True))
    if not Path(python).is_absolute() or not python.isprintable() or not site.isprintable():
        raise ValueError("use absolute, printable installation and site paths")
    args = ["-I", "-m", "neuromast.cli", "fleet", "--home", site]
    if kind == "systemd":
        if name is not None or access is not None or supervise:
            raise ValueError("the user unit only watches a site, omit client options")
        return _unit([python, *args, "watch"])

    if name is None:
        name = "neuromast_fleet"
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
        raise ValueError("use a lowercase client name like neuromast_pi, up to 32 characters")
    args.append("serve")
    if access in ("propose", "operate"):
        args.append("--" + access)
    if supervise:
        if access != "operate":
            raise ValueError("--supervise needs --access operate and an exclusive watcher")
        args.append("--supervise")
    if kind == "codex":
        return "\n".join(
            [
                f"[mcp_servers.{name}]",
                "command = " + _quoted(python),
                "args = [" + ", ".join(map(_quoted, args)) + "]",
                "startup_timeout_sec = 90",
                "tool_timeout_sec = 900",
            ]
        )
    return json.dumps({"mcpServers": {name: {"command": python, "args": args}}}, indent=2)
