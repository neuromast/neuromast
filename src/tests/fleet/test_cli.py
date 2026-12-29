"""Exercise the operator's CLI with private homes and no attached devices."""

import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.cli import main
from neuromast.fleet import boards
from neuromast.fleet.models import Ollama
from neuromast.fleet.schema import Obj

from .test_runtime import demo

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "fleet"
Command = Callable[..., Obj]


@pytest.fixture
def cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Command:
    def command(*args: str, data: Obj | bytes = b"", code: int = 0, error: bool = False) -> Obj:
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw))):
            status = main(["fleet", "--home", str(tmp_path / "home"), *args])
        result = capsys.readouterr()
        assert status == (1 if error else code), result
        assert not (result.out if error else result.err), result
        return json.loads(result.err if error else result.out)

    return command


def test_discover_then_identify_only_the_selected_port(cli: Command) -> None:
    port = "/dev/ttyACM0"

    def candidates(pattern: str) -> list[Path]:
        return [Path(port)] if Path(port).match(pattern) else []

    with (
        patch.object(boards, "Path") as path,
        patch.object(boards, "host_info", return_value={"pi_zero_2w": True}),
        patch.object(boards, "mpremote") as probe,
    ):
        path.return_value.glob.side_effect = candidates
        found = cli("discover")
        assert found["host"]["pi_zero_2w"] and found["candidates"] == [port]
        assert "error" in cli("identify", "--port", "/dev/../tmp/device", error=True)
        probe.assert_not_called()
        reply = {"platform": "rp2", "uid": "0123456789abcdef"}
        probe.return_value = reply | {"other": "ignored"}
        assert cli("identify", "--port", port) == reply
        probe.assert_called_once_with(port, boards.PROBE)


@pytest.mark.parametrize(
    "reply",
    [
        {"platform": "rp2"},
        {"platform": "esp32", "uid": "bad-identity"},
        {"platform": "unsupported-board", "uid": "0123456789ab"},
    ],
)
def test_invalid_board_identity_is_never_reported_as_success(cli: Command, reply: Obj) -> None:
    with patch.object(boards, "mpremote", return_value=reply):
        failure = cli("identify", "--port", "/dev/ttyUSB0", error=True)
    assert set(failure) == {"error"}
    assert all(value not in failure["error"] for value in reply.values())


def test_models_lists_pins_on_the_requested_port(cli: Command) -> None:
    digest = "a" * 64
    with patch.object(Ollama, "_api", autospec=True) as api:
        assert "port" in cli("models", "--port", "0", error=True)["error"]
        api.assert_not_called()
        api.return_value = {"models": [{"name": "local:1", "digest": "sha256:" + digest}]}
        assert cli("models", "--port", "11435") == {"models": {"local:1": digest}}
        api.assert_called_once()
        client, endpoint = api.call_args.args
        assert client.port == 11435 and endpoint == "tags"


def test_owner_review_and_offline_replay_before_connecting_boards(cli: Command) -> None:
    inventory = cli("init", "--site", str(EXAMPLES / "bench-site.json"))
    assert cli("inventory") == inventory
    assert inventory["devices"]["pot"] == {
        "kind": "pico",
        "deployment": "ram",
        "channels": {"soil": "adc"},
    }
    plan = cli("plan", "-", data=(EXAMPLES / "bench-program.json").read_bytes())
    rev = plan["revision"]
    assert plan["next"] == "owner_review" and "board_programs" not in plan
    with (
        patch.object(boards, "host_info", return_value={"jetson": True}),
        patch("neuromast.fleet.preflight._accessible", return_value=False),
        patch("neuromast.fleet.cycle.host_read", side_effect=AssertionError),
        patch.object(boards, "mpremote") as probe,
    ):
        report = cli("preflight", rev, code=1)
        assert report["next"] == "resolve_checks"
        failed = {
            c["device"] for c in report["checks"] if c["dependency"] == "serial" and not c["ok"]
        }
        assert failed == {"pot", "room"}
        assert "approval" in cli("deploy", rev, error=True)["error"]
        readings = {"raw": None, "temperature": 26, "humidity": 51, "memory": 4096}
        facts = cli("replay", rev, "-", data=readings)["facts"]
        assert facts["advice"]["state"] == "unknown" and facts["raw"]["value"] is None
        assert facts["temperature"]["value"] == 26 and facts["temperature"]["simulated"]
        probe.assert_not_called()
    review = cli("review", rev)
    assert set(review["board_programs"]) == {"pot", "room"}
    assert "port" in review["site"]["devices"]["room"]
    assert cli("approve", rev)["approved"]
    assert cli("review", rev)["next"] == "deploy"
    assert not cli("revoke", rev)["approved"]
    assert not cli("status")["running"]


def test_invalid_stdin_keeps_the_active_revision_and_rollback_target(cli: Command) -> None:
    first = cli("init", "--demo")["revision"]
    cli("deploy", first)
    program = demo("program")
    program["steps"]["advice"]["bias"] = -130
    second = cli("plan", "-", data=program)["revision"]
    assert cli("deploy", second)["facts"]["advice"]["value"] == "no_change"
    assert "valid JSON" in cli("plan", "-", data=b"{", error=True)["error"]
    assert "version" in cli("plan", "-", data={"version": False}, error=True)["error"]
    assert "exactly" in cli("replay", second, "-", data={}, error=True)["error"]
    assert "previous" in cli("rollback", second, error=True)["error"]
    assert cli("status")["active"] == second
    assert cli("rollback", first)["facts"]["advice"]["value"] == "inspect_pot"
    status = cli("status")
    assert status["active"] == first and status["previous"] == second
