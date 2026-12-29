"""Only a checked, durable wake may cross the host boundary."""

import json
import os
from pathlib import Path
from typing import Any

import mcp
import pytest
from fake_gateway import FakeGateway

from neuromast.agent.demo import demo
from neuromast.agent.inbox import Checkpoint, NotesWake, dispatch, identity, locked
from neuromast.agent.poll import Page, poll_notes
from neuromast.agent.wait import fleet_state
from neuromast.client import Client
from neuromast.mcp.server import build_server

SOURCE = identity("test source")


@pytest.mark.anyio
async def test_recovery_across_pages_uses_real_mcp_and_preserves_only_kinds(tmp_path: Path) -> None:
    gateway = FakeGateway()
    async with mcp.Client(build_server(gateway, "agent:reader")) as client:
        initial = await poll_notes(client)
        assert not initial.events
        for _ in range(26):
            gateway.add_note("blind", "do not persist this input")
        gateway.add_note("synthetic")
        gateway.add_note("approval_needed")
        gateway.add_note("summary")
        page = await poll_notes(client, initial.cursor)
        assert len(page.events) == 25 and page.hasMore
        with locked(tmp_path) as box:
            box.save(page.checkpoint(SOURCE, initial.cursor))
            first = dispatch(box, None, 0)["pending"]
            assert first["more"] and first["kinds"] == ["blind"] * 25
        assert "do not persist" not in (tmp_path / "state.json").read_text()
        with locked(tmp_path) as box:
            assert dispatch(box, None, 0)["pending"] == first
            box.ack(first["id"])
            assert box.saved
            later = await poll_notes(client, box.saved.cursor)
            box.save(later.checkpoint(SOURCE, box.saved.cursor))
            assert isinstance(box.pending, NotesWake)
            assert box.pending.kinds == ["blind", "approval_needed", "summary"]
            assert not box.pending.more and box.pending.id != first["id"]
        with pytest.raises(mcp.MCPError):
            gateway.grants.clear()
            await poll_notes(client, later.cursor)


@pytest.mark.anyio
async def test_unopened_client_does_not_poll() -> None:
    with pytest.raises(RuntimeError):
        await Client().poll_notes()


def test_retention_and_clock_reset_wake_even_without_readings() -> None:
    page = Page(
        resultType="complete",
        events=[],
        cursor="j7",
        truncated=False,
        hasMore=False,
        nextPollMs=10_000,
    )
    assert page.checkpoint(SOURCE, "j7").pending is None
    reset = page.checkpoint(SOURCE, "j9").pending
    assert isinstance(reset, NotesWake) and reset.gap
    cut = page.model_copy(update={"truncated": True}).checkpoint(SOURCE, "j1").pending
    assert isinstance(cut, NotesWake) and cut.gap


@pytest.mark.parametrize(
    "bad",
    [
        {"cursor": "oops"},
        {"nextPollMs": False},
        {"hasMore": True},
        {"resultType": "partial"},
        {"events": [{"data": "bad"}]},
    ],
)
def test_invalid_pages_never_advance_a_cursor(bad: dict[str, Any]) -> None:
    good = dict(
        resultType="complete",
        events=[],
        cursor="j7",
        truncated=False,
        hasMore=False,
        nextPollMs=10_000,
    )
    with pytest.raises(ValueError):
        Page.model_validate(good | bad)


def test_no_idle_rewrite_durable_recovery_and_exclusive_consumer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "a"
    initial = Checkpoint(source=SOURCE, cursor="j4")
    with locked(state) as box:
        box.save(initial)
        stamp = (state / "state.json").stat()
        box.save(initial)
        assert stamp.st_ino == (state / "state.json").stat().st_ino
        assert not stamp.st_mode & 0o077
        with pytest.raises(ValueError, match="another process"), locked(state):
            pass
        with pytest.raises(ValueError, match="different source"):
            box.bind(identity("other"))

        def failure(*args: Any, **kwargs: Any) -> None:
            raise OSError("full disk")

        monkeypatch.setattr(os, "replace", failure)
        with pytest.raises(OSError):
            box.save(Checkpoint(source=SOURCE, cursor="j5"))
        assert box.saved == initial
    assert len(list(state.iterdir())) == 1
    with locked(state) as box:
        assert box.saved == initial


def test_reject_corrupt_or_nonprivate_state_without_echoing_it(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"secret": "private data"}))
    path.chmod(0o600)
    with pytest.raises(ValueError, match="invalid wake") as result, locked(tmp_path):
        pass
    assert "private data" not in str(result.value)
    path.chmod(0o640)
    with pytest.raises(PermissionError), locked(tmp_path):
        pass
    path.unlink()
    path.symlink_to(tmp_path / "absent")
    with pytest.raises(OSError), locked(tmp_path):
        pass
    tmp_path.chmod(0o755)
    with pytest.raises(PermissionError), locked(tmp_path):
        pass


def test_stale_boolean_never_reuses_last_valid_and_baseline_alerts() -> None:
    fact: dict[str, Any] = {"state": "fresh", "value": True}
    status = {
        "active": "sha256:" + "f" * 64,
        "health": "healthy",
        "watching": True,
        "last": {"facts": {"dry": fact}},
    }
    first = fleet_state(SOURCE, None, status, "dry")
    assert first.pending and first.signal and first.signal.condition == "true"
    settled = first.model_copy(update={"pending": None})
    assert not fleet_state(SOURCE, settled, status, "dry").pending
    fact.update(state="unknown", last_valid={"value": True})
    changed = fleet_state(SOURCE, settled, status, "dry")
    assert changed.pending and changed.signal and changed.signal.condition == "unknown"
    assert "last_valid" not in changed.model_dump_json()


@pytest.mark.anyio
async def test_packaged_demo_reconnects_with_the_actual_toml_profile() -> None:
    result = await demo("codex")
    assert result["simulated"] and not result["host_app_tested"]
    assert result["wake_replayed"] and result["accepted"] and result["sampling_stopped"]
    assert result["advice"] == "inspect_pot" and result["access"] == "read"


def test_wait_never_mistakes_its_inbox_for_a_fleet_or_echoes_bad_urls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from neuromast.agent.cli import main

    args = ["wait", "--once", "--state", str(tmp_path / "inbox")]
    assert main([*args, "--home", str(tmp_path / "inbox")]) == 1
    assert not (tmp_path / "inbox").exists()
    assert main([*args, "--home", str(tmp_path)]) == 1
    assert not (tmp_path / "fleet.sqlite").exists()
    token = tmp_path / "token"
    token.write_text("private-token")
    token.chmod(0o600)
    for url in ("http://[private-url]", "https://example.com/private-url"):
        assert main([*args, "--url", url, "--token-file", str(token)]) == 1
    streams = capsys.readouterr()
    assert not streams.out
    assert "private-token" not in streams.err and "private-url" not in streams.err
