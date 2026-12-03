"""Verify the references in the draft device rule map."""

import subprocess
import sys
from pathlib import Path

import pytest

from neuromast.cli import main
from neuromast.conformance.report import RULE_CHECKS, Report
from neuromast.conformance.routes import ReadRoute
from neuromast.conformance.transport import Target
from neuromast.conformance.vectors import DEFAULT_VECTORS, replay
from neuromast.data import read_json

SRC = Path(__file__).resolve().parents[2]


def test_each_device_rule_is_mapped() -> None:
    # The packaged registry lists every device rule; test_data.py keeps it equal to the design.
    rules = read_json("registry/rules.json")["rules"]
    ids = {rule["id"] for rule in rules if rule["id"].startswith("DC-")}
    assert len(ids) == 31
    assert RULE_CHECKS.keys() == ids
    assert ids == {
        rule["id"]
        for rule in read_json("registry/rules.json")["rules"]
        if rule["id"].startswith("DC-")
    }
    for identifier, rule in RULE_CHECKS.items():
        assert rule.checks or rule.tests or rule.gap.strip(), identifier


def test_each_mapped_pytest_node_is_collected() -> None:
    collection = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert collection.returncode == 0, collection.stdout + collection.stderr
    collected = set(collection.stdout.splitlines())
    missing = {
        (identifier, node_id)
        for identifier, rule in RULE_CHECKS.items()
        for node_id in rule.tests
        if node_id not in collected
    }
    assert not missing


def test_each_mapped_conformance_check_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    vectors = Report("sim", "simulated")
    replay(DEFAULT_VECTORS, vectors)
    route = Report("sim", "simulated")
    ReadRoute(Target.parse("sim"), None, None, ("soil_raw",)).check(route)
    vector_ids = {check.id for check in vectors.checks}
    route_ids = {check.id for check in route.checks}
    assert main(["doctor"]) == 0
    output = capsys.readouterr().out
    route_ids.update(
        line.split()[1] for line in output.splitlines() if line.startswith("PASS  route/")
    )
    for identifier, rule in RULE_CHECKS.items():
        assert set(rule.vectors) <= vector_ids, identifier
        assert set(rule.route_checks) <= route_ids, identifier
