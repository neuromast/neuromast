"""A node that leaves the vector path fails its rules instead of blaming the vector inputs."""

import json

import pytest

from neuromast.cli import main
from neuromast.node.core import Node
from neuromast.sim import port


class Unlatched(Node):
    """A node whose stop ends its effects but never latches (DC-8, DC-28)."""

    def _stop(self, scope: str) -> None:
        super()._stop(scope)
        self.latched = []


def test_a_stop_that_does_not_latch_fails_the_stop_rules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(port, "Node", Unlatched)
    assert main(["conformance", "run", "--json", "-"]) == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    checks = {check["id"]: check for check in report["checks"]}
    rules = {rule["id"]: rule for rule in report["rules"]}
    assert "vectors/input" not in checks
    diverged = [
        check for check in checks.values() if "diverged from the vectors" in check["detail"]
    ]
    assert len(diverged) == 1 and diverged[0]["verdict"] == "fail"
    assert "more 8-byte random values than the vectors script" in diverged[0]["detail"]
    assert f"FAIL  {diverged[0]['id']}" in captured.err
    assert checks["serial/pair"]["verdict"] == "pass"
    assert checks["serial/stop"]["verdict"] == "fail"
    assert rules["DC-8"]["verdict"] == "fail" and rules["DC-28"]["verdict"] == "fail"
    assert checks["stdio/nm-sim-tray"]["verdict"] == "pass"
