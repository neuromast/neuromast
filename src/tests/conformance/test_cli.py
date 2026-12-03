"""Exercise the S6 CLI against the plant and adapters without a network or board."""

import importlib.metadata
import json
import os
import select
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import neuromast
from neuromast.cli import main
from neuromast.conformance.vectors import DEFAULT_VECTORS
from neuromast.contract.keys import link_key, thing_id
from neuromast.data import read_json
from neuromast.owner import private


def test_simulated_run_replays_vectors_and_accounts_for_rules(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["conformance", "run", "--target", "sim", "--rules", "--json", "-"]) == 0
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    checks = {check["id"]: check for check in report["checks"]}
    assert "Group" in captured.err
    assert report["evidence_grade"] == "simulated"
    rules = {rule["id"]: rule for rule in report["rules"]}
    assert set(rules) == {
        rule["id"]
        for rule in read_json("registry/rules.json")["rules"]
        if rule["id"].startswith("DC-")
    }
    assert set(rules) <= set(captured.err.splitlines())
    counts = report["rule_coverage"]
    assert counts == {
        "checked_by_vector": sum(
            any(not check.startswith("route/") for check in rule["checks"])
            for rule in rules.values()
        ),
        "checked_by_test": sum(bool(rule["pytest_tests"]) for rule in rules.values()),
        "unchecked": sum(not (rule["checks"] or rule["pytest_tests"]) for rule in rules.values()),
    }
    assert (
        f"Checked by vector {counts['checked_by_vector']} | "
        f"Checked by test {counts['checked_by_test']} | Unchecked {counts['unchecked']}"
    ) in captured.err
    assert rules["DC-27"]["pytest_tests"] and rules["DC-27"]["verdict"] == "skip"
    assert rules["DC-29"]["checks"] == ["route/DC-29"] and rules["DC-29"]["pytest_tests"]
    assert rules["DC-29"]["verdict"] == "skip"
    assert "deployed OS" in rules["DC-29"]["detail"]
    assert checks["route/DC-29"]["verdict"] == "pass"
    for identifier in (
        "keys",
        "serial/pair",
        "serial/drops",
        "serial/recovery",
        "serial/unknown",
        "serial/wipe",
        "stdio/nm-sim-p1s",
        "stdio/nm-sim-spectro",
        "stdio/nm-sim-tray",
        "authority-nm05/13",
        "tags-nm05/75",
    ):
        assert checks[identifier]["verdict"] == "pass"
    assert all(row["fail"] == 0 for row in report["groups"])


def test_wrong_reply_fails_with_a_check_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in DEFAULT_VECTORS.iterdir():
        (tmp_path / path.name).symlink_to(path, target_is_directory=path.is_dir())
    vector = tmp_path / "serial-nm05.jsonl"
    source = vector.read_text().splitlines()
    vector.unlink()
    row = json.loads(source[1])
    row["line"] = row["line"].replace('"window_ms":52000', '"window_ms":52001')
    row["json"] = row["json"].replace('"window_ms":52000', '"window_ms":52001')
    source[1] = json.dumps(row)
    vector.write_text("\n".join(source) + "\n")
    assert main(["conformance", "run", "--vectors", str(tmp_path), "--json", "-"]) == 1
    result = capsys.readouterr()
    checks = {check["id"]: check for check in json.loads(result.out)["checks"]}
    assert checks["serial/pair"]["verdict"] == "fail"
    assert checks["serial/session"]["verdict"] == "pass"
    assert "FAIL  serial/pair" in result.err


def test_stdio_route_reads_the_simulated_camera(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = DEFAULT_VECTORS / "fixtures" / "nm-sim-tray.config.json"
    command = shlex.join(
        [sys.executable, "-m", "neuromast.adapters.nm_sim_tray", "--config", str(config)]
    )
    output = tmp_path / "report.json"
    assert (
        main(
            [
                "conformance",
                "run",
                "--target",
                "stdio:" + command,
                "--thing",
                "urn:nm:thing:2f6d0b93a1c4e857",
                "--read-ref",
                "lens",
                "--read-ref",
                "tray",
                "--json",
                str(output),
            ]
        )
        == 0
    )
    result = json.loads(output.read_text())
    checks = {row["id"]: row["verdict"] for row in result["checks"]}
    assert checks == {
        "route/session": "pass",
        "route/describe": "pass",
        "route/read": "pass",
        "route/fixture": "skip",
    }
    assert "Evidence grade simulated" in capsys.readouterr().out


def test_pair_state_can_resume_a_simulated_serial_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / "plant.json"
    assert main(["pair", "--state", str(state)]) == 0
    paired = json.loads(capsys.readouterr().out)
    assert paired["evidence_grade"] == "simulated"
    assert stat.S_IMODE(state.stat().st_mode) == 0o600
    original = state.read_bytes()
    assert main(["pair", "--state", str(state)]) == 1
    assert state.read_bytes() == original
    secret = bytes.fromhex(json.loads(original)["s"])
    assert paired["thing"] == thing_id(secret)
    assert secret.hex() not in json.dumps(paired)
    key = tmp_path / "link"
    descriptor = os.open(key, os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(link_key(secret).hex() + "\n")
    capsys.readouterr()
    with subprocess.Popen(
        [sys.executable, "-m", "neuromast.cli", "sim", "--pty", "--state", str(state)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
    ) as simulator:
        try:
            assert simulator.stdout is not None
            assert select.select([simulator.stdout], [], [], 5)[0]
            port = simulator.stdout.readline().decode().strip()
            assert port.startswith("/dev/")
            assert (
                main(
                    [
                        "conformance",
                        "run",
                        "--target",
                        "serial:" + port,
                        "--thing",
                        paired["thing"],
                        "--link-key-file",
                        str(key),
                        "--read-ref",
                        "soil_raw",
                        "--json",
                        "-",
                    ]
                )
                == 0
            )
            captured = capsys.readouterr()
            checks = {row["id"]: row["verdict"] for row in json.loads(captured.out)["checks"]}
            assert checks["route/read"] == "pass"
        finally:
            simulator.terminate()
            simulator.wait(timeout=5)


def test_doctor_exercises_the_default_read_route(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor"]) == 0
    assert "PASS  route/read" in capsys.readouterr().out


def test_doctor_accepts_a_source_tree_on_the_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed = importlib.metadata.version

    def version(name: str) -> str:
        if name == "neuromast":  # as on the Jetson: importable from PYTHONPATH, not installed
            raise importlib.metadata.PackageNotFoundError(name)
        return installed(name)

    monkeypatch.setattr(importlib.metadata, "version", version)
    assert main(["doctor"]) == 0
    assert f"PASS  neuromast {neuromast.__version__}" in capsys.readouterr().out


def test_witnessed_grade_needs_a_reference(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "conformance",
                "run",
                "--target",
                "stdio:unstarted",
                "--thing",
                "urn:nm:thing:00" + "0" * 14,
                "--evidence-grade",
                "witnessed",
                "--json",
                "-",
            ]
        )
        == 1
    )
    assert "provide an evidence reference" in capsys.readouterr().err


def test_simulator_cannot_be_reported_as_witnessed(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "conformance",
                "run",
                "--evidence-grade",
                "witnessed",
                "--evidence-reference",
                "record",
            ]
        )
        == 1
    )
    assert "always reports simulated evidence" in capsys.readouterr().err


class _Observer:
    async def authenticate(self, token: str) -> str | None:
        return "local-observer" if token == "fixture-token" else None

    async def scopes(self, principal: str) -> frozenset[str]:
        return frozenset({"observe"}) if principal == "local-observer" else frozenset()

    async def unexpected_tool(self, principal: str, args: object) -> dict[str, object]:
        raise AssertionError("tool listing must not invoke a tool")

    describe = observe = evidence = objective = request = routine = setup = artifact = (
        unexpected_tool
    )


def mcp_gateway() -> _Observer:
    """Supply an observe-only principal to the stdio integration test."""
    return _Observer()


def test_serve_lists_the_configured_principals_tools(tmp_path: Path) -> None:
    token = tmp_path / "token"
    private(token, "fixture-token\n")
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "neuromast.cli",
            "serve",
            "--gateway",
            "tests.conformance.test_cli:mcp_gateway",
            "--token-file",
            str(token),
            "--no-channel",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        try:
            for batch in [requests[:1], requests[1:]]:
                process.stdin.write(("".join(json.dumps(r) + "\n" for r in batch)).encode())
                process.stdin.flush()
                assert select.select([process.stdout], [], [], 5)[0]
                line = process.stdout.readline()
                if not line:
                    assert process.stderr is not None
                    pytest.fail(process.stderr.read().decode())
                reply = json.loads(line)
            assert reply["id"] == 2
            assert [tool["name"] for tool in reply["result"]["tools"]] == [
                "nm_describe",
                "nm_observe",
            ]
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        assert process.returncode == 0
