"""Check what a second connection sees at the edges of an approved cycle."""

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import Fleet
from neuromast.fleet.managed import Runtimes

from .test_runtime import candidate, setup


def test_stop_during_the_final_grant_check_cancels_publication(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as runner, Fleet(tmp_path) as owner:
        plan = runner.plan(candidate())
        key = plan["state_id"]
        closed = False

        def teardown(*args: object) -> None:
            nonlocal closed
            assert not runner.db.in_transaction
            assert owner.status()["in_progress"]["operation"] == key
            closed = True

        def available() -> bool:
            assert not runner.db.in_transaction
            if closed:
                owner.stop()
            return True

        runner.available = available
        with patch.object(Runtimes, "__exit__", side_effect=teardown):
            result = runner.deploy(plan["revision"], if_state=key)
        assert result["outcome"] == "cancelled" and "facts" not in result
        assert owner.receipt(key)["outcome"] == "cancelled"
        assert owner.status()["active"] is None


def test_failed_cache_write_rolls_back_activation_and_completion_together(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        original = fleet.plan(candidate("original"))["revision"]
        fleet.deploy(original)
        change = fleet.plan(candidate("replacement"))
        key = change["state_id"]
        # Fail after the slot switch, event and receipt writes, just before commit.
        fleet.db.execute(
            "CREATE TEMP TRIGGER fail_cache BEFORE UPDATE OF last_result ON slot "
            "BEGIN SELECT RAISE(ABORT, 'cache write failed'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match="cache write failed"):
            fleet.deploy(change["revision"], if_state=key)

    with Fleet(tmp_path) as recovered:
        status = recovered.status()
        assert status["active"] == original and status["previous"] is None
        assert status["unconfirmed"]["operation"] == key
        assert recovered.history(1)[0]["action"] == "started"
        assert recovered.receipt(key)["completed"] is None
        assert recovered.deploy(change["revision"], if_state=key)["outcome"] == "unknown"
