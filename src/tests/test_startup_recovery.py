"""Local setup failures preserve the state and give a next step on stderr."""

import errno
import json
import socket
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast import cli
from neuromast.owner import setup
from neuromast.sim.port import FileStore
from neuromast.wiring import INSTALLED, JOURNAL_KEY, SIM_STATE, TOKENS


def serve(home: Path, *extra: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "neuromast.cli", "serve", "--sim", "--home", str(home), *extra],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
        text=True,
        timeout=35,
    )
    assert result.returncode == 1 and not result.stdout
    assert "Traceback" not in result.stderr
    assert len(result.stderr.splitlines()) <= 4
    return result.stderr


def test_busy_loopback_port_and_bad_state_have_recovery_steps(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        problem = serve(home, "--http", f"127.0.0.1:{occupied.getsockname()[1]}")
        assert "already in use" in problem and "--http 127.0.0.1:0" in problem
    state = home / SIM_STATE
    state.write_text('{"s":"private-test-value", "boot": false, "latched":[]}')
    damaged = state.read_bytes()
    problem = serve(home)
    assert "invalid simulator state" in problem and "fresh --home" in problem
    assert "private-test-value" not in problem
    assert state.read_bytes() == damaged


def test_bad_setup_records_never_repair_themselves_or_start_a_gateway(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "sim"
    setup(home)
    initial = (home / SIM_STATE).read_bytes()
    with patch.object(cli, "_run", side_effect=AssertionError):
        for name, bad in (
            (TOKENS, '["wrong"]'),
            (TOKENS, '{"digest": false}'),
            (JOURNAL_KEY, "bad"),
            (JOURNAL_KEY, ""),
            (INSTALLED, '{"note":"do-not-display"}'),
            (INSTALLED, "null"),
        ):
            target = home / name
            original = target.read_bytes()
            target.write_text(bad)
            assert cli.main(["serve", "--sim", "--home", str(home)]) == 1
            error = capsys.readouterr().err
            assert name in error and "fresh --home" in error and "do-not-display" not in error
            assert (home / SIM_STATE).read_bytes() == initial
            assert target.read_text() == bad
            target.write_bytes(original)
        moved = home / "original"
        (home / SIM_STATE).rename(moved)
        assert cli.main(["serve", "--sim", "--home", str(home)]) == 1
        assert SIM_STATE in capsys.readouterr().err
        assert not (home / SIM_STATE).exists() and moved.read_bytes() == initial


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"[]",
        b'{"boot":true, "s":null, "latched":[]}',
        b'{"boot":-1, "s":null, "latched":[]}',
        b'{"boot":3, "s":null, "latched":[null]}',
        b'{"boot":3, "s":null, "latched":["lamp"],"latched":[]}',
        b'{"boot":3, "s":null}',
        b'{"boot":3, "s":null, "latched":[]}' + b" " * 8193,
        b"[" * 2000 + b"]" * 2000,
    ],
)
def test_cannot_silently_clear_a_latch_on_an_invalid_record(tmp_path: Path, data: bytes) -> None:
    state = tmp_path / "sim.json"
    state.write_bytes(data)
    state.chmod(0o600)
    with pytest.raises(ValueError, match="invalid simulator state"):
        FileStore(state).load()
    assert state.read_bytes() == data


def test_simulator_keeps_last_complete_record_when_publishing_fails(tmp_path: Path) -> None:
    state = tmp_path / "sim.json"
    file = FileStore(state)
    previous = {"boot": 1, "s": None, "latched": ["lamp"]}
    file.save(previous)
    with patch("os.replace", side_effect=OSError("full disk")), pytest.raises(OSError):
        file.save({**previous, "latched": []})
    assert file.load() == previous and json.loads(state.read_bytes()) == previous
    assert list(tmp_path.iterdir()) == [state]


def test_repeated_port_errors_collapse_and_unexpected_errors_remain_visible(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fail = OSError(errno.EADDRINUSE, "busy")
    group = ExceptionGroup("server", [fail, ExceptionGroup("inner", [fail])])
    with patch.object(cli, "_serve", side_effect=group):
        assert cli.main(["serve", "--sim"]) == 1
    assert capsys.readouterr().err.count("port is already in use") == 1
    unexpected = ExceptionGroup("server", [fail, AssertionError("test bug")])
    with patch.object(cli, "_serve", side_effect=unexpected), pytest.raises(AssertionError):
        cli.main(["serve", "--sim"])


def test_bad_home_and_missing_gateway_are_useful_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "file"
    bad.write_bytes(b"keep")
    assert cli.main(["serve", "--sim", "--home", str(bad)]) == 1
    assert "writable private --home" in capsys.readouterr().err
    assert bad.read_bytes() == b"keep"
    assert cli.main(["serve", "--gateway", "nm_missing:create", "--token-file", str(bad)]) == 1
    assert "--gateway MODULE:FACTORY" in capsys.readouterr().err
