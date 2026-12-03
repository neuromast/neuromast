"""Scripted, read-only failure paths through the public neuromast entry point."""

import pwd
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from neuromast import cli


@pytest.mark.parametrize(
    ("arguments", "cause", "next_action"),
    [
        pytest.param(
            ["doctor", "--target", "serial:relative"],
            "target must be",
            "serial:/dev/...",
            id="invalid-target",
        ),
        pytest.param(
            ["doctor", "--target", "stdio:scripted"],
            "stdio target requires",
            "--thing",
            id="stdio-needs-identity",
        ),
        pytest.param(
            ["doctor", "--target", "serial:/dev/scripted", "--read-ref", "soil_raw"],
            "serial reads require",
            "--link-key-file",
            id="serial-read-needs-key",
        ),
        pytest.param(
            ["serve", "--sim", "--gateway", "scripted:factory"],
            "choose --sim, or --gateway",
            "MODULE:FACTORY with --token-file",
            id="choose-one-server",
        ),
        pytest.param(
            ["serve", "--gateway", "scripted:factory", "--soil", "0"],
            "set up the simulator",
            "add --sim",
            id="fixtures-need-sim",
        ),
        pytest.param(
            ["serve", "--gateway", "scripted:factory"],
            "for the local gateway",
            "configure --gateway and --token-file",
            id="gateway-needs-token-file",
        ),
        pytest.param(
            ["serve", "--sim", "--authority-user", "scripted"],
            "together",
            "supply --authority-socket and --authority-user",
            id="authority-options-go-together",
        ),
        pytest.param(
            ["serve", "--sim", "--http", "127.0.0.1"],
            "--http takes HOST:PORT",
            "such as 127.0.0.1:8765",
            id="http-needs-port",
        ),
        pytest.param(
            ["serve", "--sim", "--http", "0.0.0.0:8765"],
            "OAuth for remote clients is not built",
            "serve HTTP on a loopback address",
            id="http-needs-loopback",
        ),
        pytest.param(
            ["conformance", "run", "--evidence-grade", "witnessed"],
            "the simulator always reports",
            "--evidence-grade simulated",
            id="simulator-grade",
        ),
    ],
)
def test_invalid_routes_and_options_name_the_cause_and_next_action(
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    cause: str,
    next_action: str,
) -> None:
    assert cli.main(arguments) != 0
    stderr = capsys.readouterr().err
    assert stderr.startswith(f"neuromast {arguments[0]}: ")
    assert cause in stderr and next_action in stderr
    assert "Traceback" not in stderr


def test_an_unclosed_stdio_target_names_the_cause_and_how_to_correct_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = cli.main(["doctor", "--target", "stdio:'scripted"])
    stderr = capsys.readouterr().err
    if status == 0 or "closing quotation" not in stderr or "Traceback" in stderr:
        pytest.fail(f"expected a clean CLI error about the quotation, got {status}: {stderr}")
    assert "stdio:command" in stderr


def test_an_unavailable_authority_user_names_the_cause_and_how_to_correct_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    account = "scripted-missing-account"
    lookup = Mock(side_effect=KeyError(f"name not found: {account}"))
    monkeypatch.setattr(pwd, "getpwnam", lookup)
    status = cli.main(
        [
            "serve",
            "--sim",
            "--authority-socket",
            str(tmp_path / "authority.sock"),
            "--authority-user",
            account,
        ]
    )
    stderr = capsys.readouterr().err
    lookup.assert_called_once_with(account)
    if status == 0 or account not in stderr or "not found" not in stderr or "Traceback" in stderr:
        pytest.fail(f"expected a clean CLI error about the account, got {status}: {stderr}")
    assert "--authority-user" in stderr and any(
        action in stderr.lower() for action in ("use an existing", "create", "choose")
    )


def test_doctor_prints_a_camera_route_conflict(capsys: pytest.CaptureFixture[str]) -> None:
    conflict = {"route": "nm+stdio://tray/", "with": ["b"], "cause": "B also.", "next": "Bind."}
    node = {"id": "a", "title": "A", "captures": [{"ref": "f", "state": "ready"}]}
    cli._print_cameras(  # pyright: ignore[reportPrivateUsage]
        {"state": "present", "nodes": [node | {"route_conflict": conflict}]}, sys.stdout
    )
    assert capsys.readouterr().out.splitlines() == [
        "Camera a A: route conflict. B also. Bind.",
        "Camera a A / f: ready",
    ]
