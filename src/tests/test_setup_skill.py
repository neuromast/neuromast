"""Execute the setup skill's literal examples against isolated local MCP tool handlers."""

import json
import re
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import neuromast
from neuromast.fleet import Fleet, Site, boards, cycle, initialize, peers
from neuromast.fleet.models import Ollama
from neuromast.fleet.schema import Obj, decode
from neuromast.fleet.server import Surface
from tests.fleet.test_preflight_host import scripted_host_metadata
from tests.fleet.test_runtime import candidate, setup

SRC = Path(__file__).resolve().parents[1]
SKILL = SRC / "skills" / "setting-up-a-neuromast-device"
GUIDE = (SKILL / "references" / "fleet.md").read_text()
PI_REQUEST = SKILL / "assets" / "zero-plan.json"


def calls(section: str, **names: str) -> list[tuple[str, Obj]]:
    """Parse the tool names and JSON bodies from the named section exactly as published."""
    body = GUIDE.split(f"## {section}\n", 1)[1].split("\n## ", 1)[0]
    for key, value in names.items():
        body = body.replace(json.dumps(key), json.dumps(value))
    return [
        (method, json.loads(args))
        for method, args in re.findall(r"`(nm_fleet_\w+)\((\{[^\n]*?\})\)`", body)
    ]


def invoke(surface: Surface, tool: str, body: Obj) -> Obj:
    result = surface.call(tool, body)
    assert not result.is_error and result.structured_content is not None, result.content
    return dict(result.structured_content)


def test_proposal_example_survives_a_missing_counter_without_approving_or_sampling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initialize(
        tmp_path,
        Site.model_validate({"version": 1, "devices": {"host": {"kind": "pi_zero_2w"}}}),
    )
    scripted_host_metadata(tmp_path, monkeypatch)
    surface = Surface(tmp_path, "propose")
    assert PI_REQUEST.read_text() in GUIDE
    with (
        patch.object(boards, "host_info", return_value={"pi_zero_2w": True}),
        patch.object(cycle, "host_read", side_effect=AssertionError),
        patch.object(Fleet, "authorize", side_effect=AssertionError),
    ):
        inventory, status = [invoke(surface, *call) for call in calls("Start from connected tools")]
        assert inventory["access"] == "propose" and status["active"] is None
        plan = invoke(surface, "nm_fleet_plan", decode(PI_REQUEST.read_bytes()))
        revision = plan["revision"]
        preflight, normal, missing, review = [
            invoke(surface, *call) for call in calls("Propose a first Pi program", REV=revision)
        ]
        assert preflight["next"] == review["next"] == "owner_review"
        assert review["revision"] == revision and not review["approved"]
        assert all(result["mode"] == "replay" for result in (normal, missing))
        assert normal["facts"]["low_memory"]["value"] is False
        assert missing["facts"]["memory"]["state"] == "unknown"
        assert missing["facts"]["low_memory"]["value"] is None
        assert missing["facts"]["uptime"]["value"] == 600
        assert not invoke(surface, "nm_fleet_status", {})["running"]
        assert not surface.allowed("deploy")


@pytest.mark.parametrize("condition", ["finished", "interrupted", "other_revision", "missing"])
def test_recovery_examples_only_read_and_keep_evidence_separate(
    tmp_path: Path, condition: str
) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as fleet:
        proposal = fleet.plan(candidate())
        state, revision = proposal["state_id"], proposal["revision"]
        if condition == "interrupted":
            with (
                patch.object(cycle, "classify", side_effect=KeyboardInterrupt),
                pytest.raises(KeyboardInterrupt),
            ):
                fleet.deploy(revision, if_state=state)
        elif condition == "other_revision":
            fleet.deploy(fleet.plan(candidate("other"))["revision"], if_state=state)
        elif condition == "finished":
            fleet.deploy(revision, if_state=state)
        prior = fleet.history(50)

    session = Surface(tmp_path, "read")
    instructions = calls("Recover a fleet operation", BEFORE=state)
    assert instructions == [("nm_fleet_history", {"receipt": state}), ("nm_fleet_status", {})]
    receipt, status = [invoke(session, *call) for call in instructions]
    assert receipt["operation"] == state and "facts" not in receipt
    if condition == "interrupted":
        assert receipt["started"] and receipt["completed"] is None
        assert receipt["outcome"] == "unknown" and status["unconfirmed"]["operation"] == state
        assert not status["busy"] and not status["running"]
    elif condition == "missing":
        assert receipt["reason"] == "no_receipt" and receipt["outcome"] == "unknown"
    else:
        assert receipt["action"] == "deploy" and receipt["outcome"] == "ok"
        assert (receipt["revision"] == revision) == (condition == "finished")
        assert status["active"] == receipt["revision"]
        assert status["running"] and not status["watching"]
    with Fleet(tmp_path) as fleet:
        assert fleet.history(50) == prior


def test_scripted_two_site_rehearsal_never_opens_usb_ssh_or_the_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    example = SRC / "examples" / "fleet" / "rehearse_pi.py"
    assert str(example.relative_to(SRC)) in GUIDE
    with (
        patch.object(boards, "sample", side_effect=AssertionError),
        patch.object(peers, "fetch", side_effect=AssertionError),
        patch.object(Ollama, "generate", side_effect=AssertionError),
        patch.object(Fleet, "deploy", side_effect=AssertionError),
    ):
        runpy.run_path(str(example))["main"](tmp_path)
    assert capsys.readouterr().out == example.with_name("rehearsal.txt").read_text()


def test_first_reading_is_isolated_and_never_labels_an_unverified_fact_as_real(
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = SKILL / "scripts" / "first_reading.py"
    checked = subprocess.CompletedProcess(["doctor"], 0, stdout="PASS\n")
    with (
        patch.object(sys, "argv", [str(script)]),
        patch.object(subprocess, "run", return_value=checked),
        patch.object(neuromast, "observe", return_value=[{"value": "private"}]) as observe,
    ):
        assert runpy.run_path(str(script))["main"]() == 1
        chosen = observe.call_args.args[0]
        assert chosen.home and not chosen.home.exists() and not chosen.act
    reply = capsys.readouterr()
    assert "unexpected origin" in reply.err
    assert "private" not in reply.out and "FACT" not in reply.out


def test_evaluations_cover_both_routes_and_user_only_decisions() -> None:
    data = decode((SKILL / "evals" / "evals.json").read_bytes())
    scenarios: list[Obj] = data["evals"]
    cases = {case["id"]: case for case in scenarios}
    assert len(cases) == len(scenarios) and set(range(1, 12)) <= cases.keys()
    assert all((SKILL / path).is_file() for case in scenarios for path in case["files"])
    assert cases[6]["files"] == [str(PI_REQUEST.relative_to(SKILL))]
    assert "nm_observe" in " ".join(cases[4]["expectations"])
    assert "zero additional" in " ".join(cases[9]["expectations"])
    assert "GPIO9" in cases[8]["prompt"]
    assert "watching false" in cases[10]["prompt"]
    assert "pull" in cases[11]["prompt"]
