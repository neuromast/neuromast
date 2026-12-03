"""The driver host: tagged serial sessions, and `stdio` services launched per `driver.json`."""

import json
import os
import pwd
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.frame import encode_frame
from neuromast.contract.messages import Result, encode
from neuromast.gateway.driver_host import (
    RETRY_MAX_MS,
    RETRY_MIN_MS,
    Launch,
    Port,
    SerialSession,
    StdioSession,
    launch_plan,
    start,
)
from neuromast.sim.port import SimPort

from ..support import THING
from .rig import FIXTURES, Rig, Wall

ADAPTER = """
import json, os, sys
config = json.load(open(sys.argv[sys.argv.index("--config") + 1]))
secret = os.read(config["config"]["access_code"]["secret_fd"], 64).decode()
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "hello":
        result = {"v": "nm05", "boot": "t1", "rx": 8192, "tick": 5000, "cmds": 8}
    else:
        pack = [{"n": "secret_len", "v": len(secret)}]
        result = {"boot": "t1", "seq": 1, "tick": 5100, "pack": pack}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
"""


class Tampering:
    """A port that flips one character of every tag the node sends."""

    def __init__(self, port: SimPort) -> None:
        self.port = port

    def write(self, data: bytes) -> None:
        self.port.write(data)

    def read(self) -> bytes:
        lines = self.port.read().split(b"\n")
        return b"\n".join(
            line[:3] + (b"0" if line[3:4] != b"0" else b"1") + line[4:] if line else line
            for line in lines
        )


def driver() -> dict[str, Any]:
    return json.loads((FIXTURES / "nm-sim-p1s.driver.json").read_text())


def test_a_reply_whose_tag_fails_is_dropped_as_lost(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    tampered = SerialSession(Tampering(rig.port), THING, rig.session.link)
    rig.session.call("health", {})
    tampered.keys, tampered.sent, tampered.received = (
        rig.session.keys,
        rig.session.sent,
        rig.session.received,
    )
    assert tampered.call("health", {}) is None


def test_a_replayed_frame_is_dropped(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert isinstance(rig.session.call("health", {}), Result)
    rig.session.received += 5  # as if later frames had arrived: the node's next counter is old
    assert rig.session.call("health", {}) is None


def test_stale_authenticated_hello_cannot_establish_a_session(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    old = rig.session.hello()
    replay = encode_frame(rig.session.link, 0, encode(Result(1, old)))

    class Replay:
        def write(self, data: bytes) -> None:
            pass

        def read(self) -> bytes:
            return replay

    restarted = SerialSession(Replay(), THING, rig.session.link, rand=lambda n: b"\xff" * n)
    with pytest.raises(ConnectionError, match="nonce"):
        restarted.hello()
    assert restarted.keys is None
    assert (restarted.boot, restarted.tick, restarted.sent, restarted.received) == ("", 0, 0, 0)


def test_samples_keep_their_age_on_the_gateways_clock(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    hello_at = rig.link.wall_at_hello
    assert rig.drivers.observed_ms(THING, rig.session.tick - 2000) == hello_at - 2000


def test_a_serial_port_is_reopened_with_capped_monotonic_backoff(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    elapsed = Wall(0)
    rig.drivers.monotonic = elapsed
    attempts: list[int] = []
    ready = False

    def reopen() -> Port:
        attempts.append(elapsed.ms)
        if not ready:
            raise OSError("simulated serial port unplugged")
        return rig.cable

    rig.session.reopen = reopen
    old_boot = rig.session.boot
    rig.port.reboot()
    assert rig.drivers.health(THING) is None
    assert rig.drivers.reconnect() == set()
    for delay in (RETRY_MIN_MS, 500, 1000, 2000, 4000, RETRY_MAX_MS, RETRY_MAX_MS):
        rig.wall.ms += 10000  # wall time can move independently of the retry clock
        elapsed.ms += delay - 1
        assert rig.drivers.reconnect() == set()
        assert attempts[-1] == elapsed.ms - delay + 1
        elapsed.ms += 1
        assert rig.drivers.reconnect() == set()
        assert attempts[-1] == elapsed.ms
        assert rig.link.health == "offline" and rig.session.boot == old_boot

    ready = True
    rig.cable.lose.add("health")
    elapsed.ms += RETRY_MAX_MS
    assert rig.drivers.reconnect() == set()  # hello alone did not confirm the session
    assert rig.link.health == "offline" and rig.session.boot == old_boot
    rig.cable.lose.clear()
    elapsed.ms += RETRY_MAX_MS
    assert rig.drivers.reconnect() == {THING}
    assert rig.link.health == "ok" and rig.session.boot != old_boot
    assert rig.drivers.observed_ms(THING, rig.session.tick) == rig.wall.ms
    rig.port.reboot()
    assert rig.drivers.health(THING) is None
    assert rig.drivers.reconnect() == {THING}  # a new loss starts with an immediate attempt


def test_a_launch_plan_matches_the_drivers_config_exactly(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        launch_plan(driver(), THING, {"address": "10.0.0.5"}, {}, {}, False, None)
    plan = launch_plan(
        driver(), THING, {"address": "10.0.0.5"}, {"access_code": b"1234"}, {}, True, None
    )
    assert plan.config["launched_by"] == "authority"
    assert plan.config["config"]["access_code"] == {"secret_fd": 3}


def test_the_driver_host_does_not_start_a_service_with_an_output(tmp_path: Path) -> None:
    plan = launch_plan(
        driver(), THING, {"address": "10.0.0.5"}, {"access_code": b"1234"}, {}, True, None
    )
    with pytest.raises(PermissionError):
        start(plan, tmp_path, "driver_host")


def test_a_service_gets_its_secret_on_a_read_once_descriptor_and_never_in_its_file(
    tmp_path: Path,
) -> None:
    script = tmp_path / "adapter.py"
    script.write_text(ADAPTER)
    spec = driver() | {"entry": [sys.executable, "-I", str(script)]}
    plan = launch_plan(
        spec, THING, {"address": "10.0.0.5"}, {"access_code": b"s3cret!"}, {}, False, None
    )
    port = start(plan, tmp_path, "driver_host")
    try:
        session = StdioSession(port)
        assert session.hello(THING)["boot"] == "t1"
        reading = session.call("read", {"refs": ["status"]})
        assert isinstance(reading, Result) and reading.result["pack"] == [
            {"n": "secret_len", "v": 7}
        ]
        written = next(tmp_path.glob("*.config.json"))
        assert b"s3cret" not in written.read_bytes()
        assert oct(written.stat().st_mode & 0o777) == "0o600"
    finally:
        port.close()
    assert not written.exists()


def test_output_adapter_uses_fixed_unprivileged_delegation_and_private_descriptors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "adapter"
    workdir.mkdir(0o710)
    (workdir / "state").mkdir(0o700)
    identity = pwd.struct_passwd(
        ("adapter", "", os.geteuid(), workdir.stat().st_gid, "", "/", "/bin/false")
    )

    def lookup(_name: str) -> pwd.struct_passwd:
        return identity

    monkeypatch.setattr(pwd, "getpwnam", lookup)
    spec = driver() | {"entry": ["/opt/neuromast/adapter"]}
    plan = launch_plan(
        spec,
        THING,
        {"address": "10.0.0.5"},
        {"access_code": b"only-this-adapter"},
        {},
        True,
        "adapter",
    )
    popen = subprocess.Popen

    def delegated(command: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        (fd,) = kwargs["pass_fds"]
        config = workdir / "adapter.config.json"
        assert command == [
            "/usr/bin/sudo",
            "-n",
            "-C",
            str(fd + 1),
            "-u",
            f"#{identity.pw_uid}",
            "--",
            "/opt/neuromast/adapter",
            "--config",
            str(config),
        ]
        assert kwargs["user"] is None and kwargs["group"] is None
        assert config.stat().st_mode & 0o777 == 0o640
        assert config.stat().st_uid == os.geteuid() and config.stat().st_gid == identity.pw_gid
        assert json.loads(config.read_text())["config"]["access_code"] == {"secret_fd": fd}
        assert b"only-this-adapter" not in config.read_bytes()
        assert os.read(fd, 1024) == b"only-this-adapter"
        assert os.read(fd, 1) == b""
        return popen(["/usr/bin/true"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    monkeypatch.setattr(subprocess, "Popen", delegated)
    port = start(plan, workdir, "authority", delegate=True)
    port.close()
    assert not (workdir / "adapter.config.json").exists()


def _simulated_printer(account: str) -> Launch:
    spec = driver() | {"entry": [sys.executable, "-I", "-m", "neuromast.adapters.nm_sim_p1s"]}
    thing = json.loads((FIXTURES / "nm-sim-p1s.installed.json").read_text())["id"]
    return launch_plan(
        spec,
        thing,
        {"address": "192.0.2.1"},
        {"access_code": b"scripted-credential"},
        {"job": ["pause", "resume", "cancel"]},
        True,
        account,
    )


def _assert_packaged_adapter_recovers(plan: Launch, workdir: Path) -> None:
    port = start(plan, workdir, "authority", delegate=True)
    try:
        session = StdioSession(port)
        boot = session.hello(plan.thing)["boot"]
        stopped = session.call("stop", {"scope": "printer", "cmd": "scripted-stop"})
        assert isinstance(stopped, Result) and stopped.result["latched"] is True
    finally:
        port.close()
    port = start(plan, workdir, "authority", delegate=True)
    try:
        session = StdioSession(port)
        assert session.hello(plan.thing)["boot"] != boot
        health = session.call("health", {})
        assert isinstance(health, Result) and health.result["latched"] == ["printer"]
    finally:
        port.close()


def test_packaged_adapter_journal_recovers_with_a_read_only_config_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "printer"
    workdir.mkdir(0o710)
    (workdir / "state").mkdir(0o700)
    plan = _simulated_printer(pwd.getpwuid(os.geteuid()).pw_name)
    popen = subprocess.Popen

    def delegated(command: list[str], *, pass_fds: list[int], **_: Any) -> subprocess.Popen[bytes]:
        # Deny writes to the config directory until the packaged child has exited.
        # This emulates the adapter's permissions without requiring a local sudo policy.
        workdir.chmod(0o510)
        process = popen(
            command[7:],
            pass_fds=pass_fds,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            umask=0o077,
        )
        wait = process.wait

        def restore_directory(timeout: float | None = None) -> int:
            try:
                return wait(timeout)
            finally:
                workdir.chmod(0o710)

        monkeypatch.setattr(process, "wait", restore_directory)
        return process

    monkeypatch.setattr(subprocess, "Popen", delegated)
    _assert_packaged_adapter_recovers(plan, workdir)
    assert not list(workdir.glob("*.sqlite3"))
    assert len(list((workdir / "state").glob("journal-*.sqlite3"))) == 1


def test_packaged_adapter_recovers_across_real_sudo_launches() -> None:
    account = os.environ.get("NEUROMAST_TEST_ADAPTER_ACCOUNT")
    directory = os.environ.get("NEUROMAST_TEST_ADAPTER_WORKDIR")
    if account is None and directory is None:
        pytest.skip("requires a disposable host with the documented adapter sudo delegation")
    assert account and directory, "set both delegated adapter test variables"
    assert os.geteuid() != 0 and pwd.getpwnam(account).pw_uid not in (0, os.geteuid())
    _assert_packaged_adapter_recovers(_simulated_printer(account), Path(directory))


@pytest.mark.parametrize("layout", ["missing", "symlink", "group-accessible"])
def test_delegation_refuses_an_unprotected_state_directory(
    layout: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "printer"
    workdir.mkdir(0o710)
    state = workdir / "state"
    if layout == "symlink":
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir(0o700)
        state.symlink_to(elsewhere, target_is_directory=True)
    elif layout == "group-accessible":
        state.mkdir(0o750)
    plan = _simulated_printer(pwd.getpwuid(os.geteuid()).pw_name)

    def unexpected_launch(*_args: object, **_kwargs: object) -> None:
        pytest.fail("launched an adapter without a private state directory")

    monkeypatch.setattr(subprocess, "Popen", unexpected_launch)
    with pytest.raises(PermissionError, match="state directory"):
        start(plan, workdir, "authority", delegate=True)


@pytest.mark.skipif(os.geteuid() != 0, reason="switching test UIDs needs a privileged runner")
def test_output_adapter_only_inherits_its_credential_across_distinct_uids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = list({p.pw_gid: p for p in pwd.getpwall() if 0 < p.pw_uid < 65534}.values())
    if len(accounts) < 2:
        pytest.skip("the credential test needs two unprivileged accounts with distinct groups")
    adapter, other = accounts[:2]
    with tempfile.TemporaryDirectory(prefix="nm-adapter-", dir="/tmp") as directory:
        root = Path(directory)
        root.chmod(0o711)
        workdir = root / "adapter"
        workdir.mkdir()
        os.chown(workdir, os.geteuid(), adapter.pw_gid)
        workdir.chmod(0o2710)
        state = workdir / "state"
        state.mkdir(0o700)
        os.chown(state, adapter.pw_uid, adapter.pw_gid)
        state.chmod(0o700)
        private = root / "authority"
        private.mkdir(mode=0o700)
        another = private / "other-adapter.key"
        another.write_bytes(b"other vendor secret")
        script = root / "adapter.py"
        script.write_text(
            "import os, sys\n"
            "assert os.geteuid() == int(sys.argv[1])\n"
            "assert not os.access(sys.argv[2], os.R_OK)\n" + ADAPTER
        )
        spec = driver() | {
            "entry": [sys.executable, str(script), str(adapter.pw_uid), str(another)]
        }
        plan = launch_plan(
            spec,
            THING,
            {"address": "10.0.0.5"},
            {"access_code": b"this adapter"},
            {},
            True,
            adapter.pw_name,
        )
        popen = subprocess.Popen

        def delegate(
            command: list[str], *, pass_fds: tuple[int, ...], **_: Any
        ) -> subprocess.Popen[bytes]:
            # Use the runner's UID switch to exercise filesystem and FD isolation without
            # installing policy in the test host's sudoers database.
            assert command[5] == f"#{adapter.pw_uid}"
            return popen(
                command[7:],
                user=adapter.pw_uid,
                group=adapter.pw_gid,
                extra_groups=[],
                pass_fds=pass_fds,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )

        with monkeypatch.context() as launch:
            launch.setattr(subprocess, "Popen", delegate)
            port = start(plan, workdir, "authority", delegate=True)
        try:
            session = StdioSession(port)
            session.hello(THING)
            reply = session.call("read", {"refs": ["status"]})
            assert isinstance(reply, Result)
            assert reply.result["pack"] == [{"n": "secret_len", "v": len(b"this adapter")}]
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import os, sys; assert all(not os.access(p, os.R_OK) for p in sys.argv[1:])",
                    str(workdir / "adapter.config.json"),
                    str(another),
                ],
                user=other.pw_uid,
                group=other.pw_gid,
                extra_groups=[],
                check=True,
                timeout=5,
            )
        finally:
            port.close()
