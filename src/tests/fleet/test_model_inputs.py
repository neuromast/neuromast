"""Check the exact prompts an approved model receives, without starting a model or device."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from neuromast.fleet import Fleet, Program, Site, boards, cycle, initialize, peers, process
from neuromast.fleet.models import Generation, Ollama
from neuromast.fleet.plan import Plan
from neuromast.fleet.schema import Generate, Model, Obj
from neuromast.gateway.times import iso, system_clock

from .test_pi import example


def reading(value: float, unit: str) -> Obj:
    now = system_clock()
    return {
        "observed": iso(now),
        "valid_until": iso(now + 120_000),
        "kind": "computed",
        "state": "fresh",
        "simulated": True,
        "value": value,
        "unit": unit,
    }


@pytest.fixture
def prompts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture the final serialized prompt, including numeric spelling and metadata."""
    sent: list[str] = []

    def reply(self: Ollama, path: str, body: Obj | None = None, timeout: int = 10) -> Obj:
        if path == "ps":
            return {"models": []}
        assert path == "generate" and body
        sent.append(body["prompt"])
        label = "wait" if "no_change" in body["prompt"] else "inspect"
        return {"model": body["model"], "done": True, "response": json.dumps({"label": label})}

    monkeypatch.setattr(Ollama, "verify", Mock())
    monkeypatch.setattr(Ollama, "_api", reply)
    monkeypatch.setattr(boards, "host_info", lambda: {"jetson": True})
    monkeypatch.setattr(boards, "sample", Mock(side_effect=AssertionError))
    monkeypatch.setattr(cycle, "host_read", Mock(return_value=4321.0))
    monkeypatch.setattr(peers, "fetch", Mock(return_value={"dry_index": reading(98, "%")}))
    return sent


@pytest.mark.parametrize("template", ["jetson", "pi-jetson"])
def test_shipped_model_checks_use_the_same_units_as_the_first_cycle(
    tmp_path: Path, prompts: list[str], template: str
) -> None:
    initialize(tmp_path, Site.model_validate(example(template, "site")))
    samples = {"raw": 27800, "temperature": 26, "humidity": 55}
    with Fleet(tmp_path) as fleet, patch.object(boards, "sample", return_value=samples):
        review = fleet.plan(Program.model_validate(example(template, "program")))
        fleet.authorize(review["revision"], approve=True)
        result = fleet.deploy(review["revision"])
        assert result["outcome"] == "ok"
        assert len(prompts) == 3 and prompts[0] == prompts[2]
        assert fleet.report()["model_checks"] == {"passed": 2, "failed": 0}
        assert review["operations"][-1]["check_units"] == {"temperature": "Cel"}
        assert "live_only_units" not in review


def test_unit_sensitive_failure_blocks_activation_before_opening_a_board(
    tmp_path: Path,
) -> None:
    def model_reply(model: Model, step: Generate, facts: Obj) -> Generation:
        # This model passes both value-only checks but fails the actual temperature prompt.
        inspect = facts["advice"]["value"] == "inspect_pot" and "unit" not in facts["temperature"]
        return Generation("inspect" if inspect else "wait", 0)

    site = example("jetson", "site")
    site["devices"]["room"]["deployment"] = "resident"
    initialize(tmp_path, Site.model_validate(site))
    program = example("jetson", "program")
    with (
        Fleet(tmp_path) as fleet,
        patch.object(boards, "host_info", return_value={"jetson": True}),
        patch.object(boards, "install") as install,
        patch.object(boards, "sample", side_effect=AssertionError),
        patch.object(Ollama, "verify"),
        patch.object(Ollama, "generate", side_effect=model_reply) as generate,
    ):
        revision = fleet.plan(Program.model_validate(program))["revision"]
        fleet.authorize(revision, approve=True)
        result = fleet.deploy(revision)
        generate.assert_called_once()
        assert result["outcome"] == "failed" and result["checks"][0]["actual"] == "wait"
        assert fleet.status()["active"] is None
        install.assert_not_called()


def test_mixed_model_inputs_preserve_counts_and_all_declared_units(
    tmp_path: Path, prompts: list[str]
) -> None:
    site = example("jetson", "site")
    site["devices"]["probe"] = {
        "kind": "adapter",
        "executable": "/unused",
        "digest": "sha256:" + "a" * 64,
        "inputs": 0,
        "output": "number",
        "fact_kind": "measured",
        "unit": "K",
    }
    initialize(tmp_path, Site.model_validate(site))
    program = example("jetson", "program")
    steps = program["steps"]
    steps["sensor"] = {"op": "invoke", "device": "probe", "inputs": []}
    steps["index"] = {"op": "dry_index", "source": "raw", "wet": 18000, "dry": 28000}
    samples = {"raw": 27800, "temperature": 26, "humidity": 55}
    values = samples | {"dry_index": 98, "index": 98, "memory": 4321, "sensor": 293}
    steps["summary"].update(inputs=list(values), checks=[{"inputs": values, "expected": "inspect"}])
    with (
        Fleet(tmp_path) as fleet,
        patch.object(boards, "sample", return_value=samples),
        patch.object(process, "invoke", return_value=293.0),
    ):
        plan = fleet.plan(Program.model_validate(program))
        fleet.authorize(plan["revision"], approve=True)
        assert fleet.deploy(plan["revision"])["outcome"] == "ok"
        assert len(prompts) == 2 and prompts[0] == prompts[1]
        sent = json.loads(prompts[0].split("Input facts:\n")[-1])
        assert type(sent["raw"]["value"]) is int
        operation = plan["operations"][-1]
        assert operation["check_adc_counts"] == ["raw"]
        assert operation["check_units"] == {
            "temperature": "Cel",
            "humidity": "%RH",
            "memory": "MiB",
            "sensor": "K",
            "dry_index": "%",
            "index": "%",
        }
        for ref, unit in operation["check_units"].items():
            assert sent[ref]["unit"] == unit


def test_peer_and_gateway_units_are_explicitly_live_only(prompts: list[str]) -> None:
    site = example("pi-jetson", "site")
    site["devices"]["gateway"] = {
        "kind": "gateway",
        "port": 8000,
        "token_file": "/unused",
        "producers": {"water": "level"},
    }
    program = example("pi-jetson", "program")
    steps = program["steps"]
    steps["water"] = {"op": "read", "device": "gateway", "channel": "water"}
    values = {"water": 12, "dry_index": 98, "temperature": 26}
    steps["summary"].update(inputs=list(values), checks=[{"inputs": values, "expected": "inspect"}])
    plan = Plan.build(Site.model_validate(site), Program.model_validate(program))
    runner = cycle.Cycle(plan, lambda: True)
    runner.cache["gateway"] = (system_clock(), {"level": reading(12, "mm")})
    with patch.object(boards, "sample", return_value={"humidity": 55, "temperature": 26}):
        runner.prepare()
        assert runner.run()["summary"]["state"] == "fresh"
    assert plan.describe()["live_only_units"] == ["dry_index", "water"]
    check, actual = [json.loads(p.split("Input facts:\n")[-1]) for p in prompts]
    assert check["temperature"] == actual["temperature"] == {"value": 26, "unit": "Cel"}
    assert check["water"] == {"value": 12} and actual["water"]["unit"] == "mm"
    assert check["dry_index"] == {"value": 98} and actual["dry_index"]["unit"] == "%"


def test_changed_checks_require_new_review_but_unchecked_prompts_keep_their_revision() -> None:
    site = Site.model_validate(example("jetson", "site"))
    program = example("jetson", "program")
    # Both historical revisions used this instruction, before the example was clarified.
    program["steps"]["summary"]["instruction"] = (
        "If advice is inspect_pot, return inspect. Otherwise return wait."
    )
    original = "sha256:bf62903a296a4217a34dabba4f7000b26a28ad316f393decb172897c31183a2e"
    assert Plan.build(site, Program.model_validate(program)).revision != original
    program["steps"]["summary"]["checks"] = []
    unchecked = Plan.build(site, Program.model_validate(program))
    assert unchecked.revision == (
        "sha256:291b0e15fcf5045469a255feab73c9b3fb6fcd398026118a04370e4d8881d95b"
    )
