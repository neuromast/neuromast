"""The owner's first step on the simulator: pair nm-sim and issue local grants.

Simulated only. Run it as its own process (`python -m neuromast.owner HOME`): it holds `S`
while pairing, and the MCP server's process must never. `neuromast serve --sim` runs it once,
when HOME has no journal key, the last record it writes. The grants are the v0.5 fixture
grants moved onto this thing. The act grant's simulated window starts at pairing.
The owner may issue a separate build token or add build scope to the simulated act token.
Live pulses require a separate owner approval.
"""

import argparse
import json
import os
import secrets
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

from neuromast.contract.canonical import digest
from neuromast.gateway.authority import Service
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import DAY_MS, Clock, iso, parse_iso, system_clock
from neuromast.sim.plant import FW, MANIFEST

from .wiring import (
    ACT_TOKEN,
    AUTHORITY,
    BUILD_TOKEN,
    INSTALLED,
    JOURNAL_KEY,
    READ_TOKEN,
    SIM_STATE,
    TOKENS,
    SimPipe,
    token_digest,
)

FIXTURE_THING = "31b611ee33e02a2d"
GRANT_DAYS = 90


def fixture(name: str, thing: str) -> dict[str, Any]:
    """A packaged v0.5 fixture record, moved onto `thing` (a `urn:nm:thing:` id)."""
    text = files("neuromast.sim").joinpath(name).read_text(encoding="utf-8")
    return json.loads(text.replace(FIXTURE_THING, thing.rpartition(":")[2]))


def private(path: Path, text: str) -> None:
    """Create a file only its owner can read; refuse to overwrite one."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)


def setup(
    home: Path,
    clock: Clock = system_clock,
    *,
    authority_db: Path | None = None,
    build: bool = False,
    routine_build: bool = False,
) -> str:
    """Pair a simulated plant and issue tokens for the owner's selected simulator grants."""
    if home.exists() and any(home.iterdir()):
        raise FileExistsError(f"{home} is not empty; remove it to pair a new simulated plant")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    home.chmod(0o700)  # an empty directory that already existed keeps its old mode otherwise
    db = authority_db or home / AUTHORITY
    if db.exists():
        raise FileExistsError(f"{db} already exists")
    if authority_db is not None:
        parent = db.parent.stat()
        if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
            raise PermissionError("the authority database requires an owner-only directory")
    service = Service(db, clock)
    try:
        port = SimPipe(home / SIM_STATE, window=True)
        try:
            thing = service.pair(port, "nm-sim-plant@1.0.0", FW, digest(MANIFEST))
            paired = clock()
        finally:
            port.close()
        installed = fixture("nm-sim-plant.installed.json", thing)
        service.put_thing(installed)
        (home / INSTALLED).write_text(json.dumps(installed))
        expires = iso(paired + GRANT_DAYS * DAY_MS)
        table: dict[str, str] = {}
        for name, token_file in (("grant.json", ACT_TOKEN), ("grant-reader.json", READ_TOKEN)):
            grant: dict[str, Any] = fixture(name, thing) | {"expires": expires}
            if token_file == ACT_TOKEN:
                if routine_build:
                    grant["scopes"].append("build")
                for effect in grant["effects"]:
                    armed = effect["armed"]
                    duration = parse_iso(armed["until"]) - parse_iso(armed["from"])
                    armed["from"], armed["until"] = iso(paired), iso(paired + duration)
                grant["purpose"] += (
                    ". The simulated window starts at pairing. "
                    "Live pulses require a separate owner approval."
                )
            grant["digest"] = record_digest(grant)
            service.put_grant(grant)
            token = secrets.token_urlsafe(32)
            private(home / token_file, token + "\n")
            table[token_digest(token)] = grant["principal"]
        if build:
            builder: dict[str, Any] = fixture("grant-reader.json", thing) | {
                "id": "grant:sim-builder",
                "principal": "agent:sim-builder",
                "scopes": ["observe", "build"],
                "purpose": "Build artifacts for the simulated plant",
                "expires": expires,
            }
            service.put_grant(builder | {"digest": record_digest(builder)})
            token = secrets.token_urlsafe(32)
            private(home / BUILD_TOKEN, token + "\n")
            table[token_digest(token)] = builder["principal"]
        private(home / TOKENS, json.dumps(table))
        private(home / JOURNAL_KEY, secrets.token_hex(32))
    finally:
        service.close()
    return thing


def main() -> None:
    """Set up a simulator home and print its thing id on stderr."""
    parser = argparse.ArgumentParser(prog="neuromast-owner", description=__doc__)
    parser.add_argument("home", type=Path, help="the simulator's records")
    parser.add_argument(
        "--authority-db", type=Path, help="pair into a separate, private authority database"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", action="store_true", help="issue a separate build token")
    mode.add_argument(
        "--routine-build", action="store_true", help="give the simulator act token build scope"
    )
    args = parser.parse_args()
    try:
        thing = setup(
            args.home,
            authority_db=args.authority_db,
            build=args.build,
            routine_build=args.routine_build,
        )
    except OSError as error:
        raise SystemExit(f"neuromast owner: {error}") from None
    print(f"Paired simulated thing {thing}; evidence grade simulated.", file=sys.stderr)


if __name__ == "__main__":
    main()
