"""Correlate starts, completions and interrupted cycles without repeating any work."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from neuromast.errors import FleetToolError
from neuromast.fleet import Fleet, cycle
from neuromast.fleet.server import Surface

from .test_runtime import candidate, setup


def test_tracked_id_is_visible_before_execution_and_after_reconnect(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet, Fleet(tmp_path) as reader:
        plan = fleet.plan(candidate())
        key = plan["state_id"]
        cursor = reader.status()["cursor"]

        def classify(*args: object) -> str:
            progress = reader.status()["in_progress"]
            start = reader.changes(cursor, 1)["events"][0]
            assert start["result"] == {"operation": "deploy", "operation_id": key}
            assert progress["operation"] == key
            assert progress["started"] == start["seq"]
            return "inspect_pot"

        with patch.object(cycle, "classify", side_effect=classify):
            fleet.deploy(plan["revision"], if_state=key)
    with Fleet(tmp_path) as reader:
        start, end = reader.changes(cursor)["events"]
        assert start["result"]["operation_id"] == end["result"]["operation"] == key
        assert reader.receipt(key)["completed"] == end["seq"]


@pytest.mark.parametrize("scheduled", [True, False])
def test_untracked_sample_can_be_matched_without_a_lasting_receipt(
    tmp_path: Path, scheduled: bool
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(candidate())["revision"]
        fleet.deploy(rev)
        before = fleet.status()
        if scheduled:
            fleet.scheduled(rev, before["last_at"])
        else:
            fleet.run(rev)
        end, start = fleet.history(2)
        assert start["result"]["operation"] == end["action"] == "run"
        key = start["result"]["operation_id"]
        assert key == end["result"]["operation_id"]
        assert "operation" not in end["result"]
        assert key != before["state_id"] == fleet.status()["state_id"]
        assert fleet.receipt(key)["reason"] == "no_receipt"

        with (
            patch.object(cycle, "classify", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            fleet.run(rev)
    with Fleet(tmp_path) as reader:
        interrupted = reader.history(1)[0]["result"]["operation_id"]
        assert interrupted != key
        assert reader.status()["unconfirmed"]["operation"] == interrupted


@pytest.mark.parametrize("reason", ["failed", "cancelled"])
def test_python_exception_names_the_recorded_failure(tmp_path: Path, reason: str) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        plan = fleet.plan(candidate())
    surface = Surface(tmp_path, "operate")
    fields = {"revision": plan["revision"], "if_state": plan["state_id"]}
    grant = Mock(side_effect=[True, False]) if reason == "cancelled" else None
    with patch.object(cycle, "classify", side_effect=ValueError):
        result = surface.call("nm_fleet_deploy", fields, available=grant)
    assert result.is_error and result.structured_content
    assert result.structured_content["outcome"] == reason
    with patch.object(cycle.Cycle, "run", side_effect=AssertionError):
        recorded = surface.call("nm_fleet_deploy", fields)
    assert recorded.is_error and recorded.structured_content
    assert recorded.structured_content["outcome"] == "recorded"
    error = FleetToolError(recorded.structured_content)
    assert error.reason == reason and error.next == "read_status"
    assert error.data["outcome"] == "recorded"
    assert reason in str(error) and fields["if_state"] not in str(error)
