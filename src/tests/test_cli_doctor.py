"""`neuromast doctor` fails an incomplete install and never prints device control bytes."""

import importlib.util
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path

import pytest

from neuromast import cli
from neuromast.conformance.report import Report


def test_doctor_fails_an_install_without_the_mcp_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    find_spec = importlib.util.find_spec

    def missing_server(name: str, package: str | None = None) -> ModuleSpec | None:
        return None if name == "neuromast.mcp.serve" else find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", missing_server)
    assert cli.main(["doctor"]) == 1
    assert "FAIL  MCP server entry point is unavailable" in capsys.readouterr().out


def test_doctor_fails_an_install_without_its_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "DEFAULT_VECTORS", tmp_path / "vectors")
    assert cli.main(["doctor"]) == 1
    assert "FAIL  default vector inputs absent" in capsys.readouterr().out


def test_doctor_shows_control_characters_in_device_text(capsys: pytest.CaptureFixture[str]) -> None:
    forged = "cam\x1b[2J\x1b[1;1HPASS  route/DC-29  isolated\x1b]0;owned\x07\x7f\x9b\n"
    node = {"id": "urn:nm:thing:0000000000000001", "title": forged}
    conflict = {"cause": forged, "next": "Bind."}
    capture = {"ref": "frame\r", "state": "unavailable", "cause": forged, "next": "Retry."}
    cli._print_cameras(  # pyright: ignore[reportPrivateUsage]
        {"state": "present", "nodes": [node | {"route_conflict": conflict, "captures": [capture]}]},
        sys.stdout,
    )
    cli._print_cameras(  # pyright: ignore[reportPrivateUsage]
        {"state": "unavailable", "cause": forged, "next": forged}, sys.stdout
    )
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 3
    assert not any(ord(c) < 0x20 or 0x7F <= ord(c) < 0xA0 for c in out.replace("\n", ""))
    assert r"cam\x1b[2J\x1b[1;1HPASS" in out and r"\x07\x7f\x9b\x0a" in out


def test_doctor_shows_control_characters_in_a_check_detail(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forged(args: object, report: Report) -> None:
        report.add("route/DC-29", "placement", "fail", "bad\x1b[2K\rPASS  route/DC-29  fine")

    monkeypatch.setattr(cli, "_authority_check", forged)
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out
    assert r"FAIL  route/DC-29  bad\x1b[2K\x0dPASS  route/DC-29  fine" in out
