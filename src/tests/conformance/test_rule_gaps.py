"""Rules whose vector checks leave part of the rule to pytest report a skip, not a pass."""

import json

import pytest

from neuromast.cli import main


@pytest.mark.parametrize(
    ("rule", "missing"),
    [("DC-15", "settl"), ("DC-23", "pending hello")],
)
def test_a_rule_the_vectors_cover_in_part_is_skipped_with_its_gap(
    capsys: pytest.CaptureFixture[str], rule: str, missing: str
) -> None:
    assert main(["conformance", "run", "--json", "-"]) == 0
    rules = {item["id"]: item for item in json.loads(capsys.readouterr().out)["rules"]}
    assert rules[rule]["verdict"] == "skip"
    assert missing in rules[rule]["detail"]
    assert any("test_node_rules.py" in test for test in rules[rule]["pytest_tests"])
