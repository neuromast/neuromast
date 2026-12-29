"""Exercise the Pi snapshot transport with OpenSSH and two temporary fleets."""

import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from neuromast.fleet import Fleet, Program, Site, initialize
from neuromast.fleet.schema import Obj
from neuromast.gateway.times import parse_iso
from tests.fleet.test_runtime import candidate, demo, setup


def assert_fresh(result: Obj, revision: str, sample: Obj) -> None:
    assert result["outcome"] == "ok", result
    fact = result["facts"]["dry_index"]
    assert fact["state"] == "fresh" and fact["peer_revision"] == revision
    for key in ("value", "kind", "unit", "observed", "valid_until", "simulated"):
        assert fact[key] == sample[key]
    advice = result["facts"]["advice"]
    assert advice["state"] == "fresh" and advice["value"] == "inspect_pot"


def receive(home: Path, revision: str, original: Obj) -> None:
    site = demo("site")
    site["min_interval_s"] = 1
    site["devices"]["station"] = {
        "kind": "peer",
        "ssh_alias": "nm-station",
        "ssh_config": str(home / "ssh_config"),
        "revision": revision,
        "channels": {"soil": "dry_index"},
    }
    initialize(home / "receiver", Site.model_validate(site))
    program = demo("program")
    program["steps"]["dry_index"] = {"op": "read", "device": "station", "channel": "soil"}
    with Fleet(home / "receiver") as receiver:
        rev = receiver.plan(Program.model_validate(program))["revision"]
        receiver.authorize(rev, approve=True)
        assert_fresh(receiver.deploy(rev), revision, original)

        with Fleet(home / "station") as station:
            station.stop()
        time.sleep(site["min_interval_s"])
        second = receiver.run(rev)
        assert second["outcome"] == "degraded", second
        for name in ("dry_index", "advice"):
            assert second["facts"][name]["state"] == "unknown"
            assert second["facts"][name]["value"] is None
        assert second["facts"]["warmth"]["state"] == "fresh"

        with Fleet(home / "station") as station:
            restored = station.deploy(revision)["facts"]["dry_index"]
        assert parse_iso(restored["observed"]) > parse_iso(original["observed"])
        time.sleep(site["min_interval_s"])
        assert_fresh(receiver.run(rev), revision, restored)


async def exercise(home: Path, ssh: Any) -> None:
    setup(home / "station")
    with Fleet(home / "station") as station:
        revision = station.plan(candidate())["revision"]
        original = station.deploy(revision)["facts"]["dry_index"]

    host = ssh.generate_private_key("ssh-ed25519")
    user = ssh.generate_private_key("ssh-ed25519")
    key = home / "identity"
    key.write_bytes(user.export_private_key())
    key.chmod(0o600)
    replies: list[subprocess.CompletedProcess[str]] = []

    async def snapshot(process: Any) -> None:
        if process.command != "neuromast-snapshot":
            process.exit(1)
            return
        cmd = [
            sys.executable,
            "-m",
            "neuromast.cli",
            "fleet",
            "--home",
            str(home / "station"),
            "snapshot",
            revision,
            "dry_index",
        ]
        result = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=20
        )
        replies.append(result)
        if result.returncode == 0:
            process.stdout.write(result.stdout)
        process.exit(result.returncode)

    async with ssh.listen(
        "127.0.0.1",
        0,
        config=None,
        server_host_keys=[host],
        process_factory=snapshot,
        authorized_client_keys=ssh.import_authorized_keys(
            "restrict " + user.export_public_key().decode()
        ),
    ) as server:
        known = home / "known_hosts"
        known.write_text(f"[127.0.0.1]:{server.get_port()} " + host.export_public_key().decode())
        config = home / "ssh_config"
        config.write_text(
            f"Host nm-station\n  HostName 127.0.0.1\n  Port {server.get_port()}\n  User fixture\n"
            f'  IdentityFile "{key}"\n  IdentityAgent none\n  IdentitiesOnly yes\n'
            f'  UserKnownHostsFile "{known}"\n  GlobalKnownHostsFile none\n'
        )
        config.chmod(0o600)
        # Keep the server's event loop free while the synchronous receiver waits for OpenSSH.
        await asyncio.to_thread(receive, home, revision, original)
    assert [r.returncode for r in replies] == [0, 1, 0], replies
    for reply in (replies[0], replies[2]):
        assert list(json.loads(reply.stdout)["facts"]) == ["dry_index"]


def test_snapshot_over_openssh() -> None:
    ssh = pytest.importorskip("asyncssh")
    if not shutil.which("ssh", path="/usr/bin:/bin"):
        pytest.skip("install the OpenSSH client")
    with TemporaryDirectory() as home:
        asyncio.run(exercise(Path(home), ssh))
