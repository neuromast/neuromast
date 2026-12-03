"""The recipe skill: its front matter, its rules, and those rules applied to a fixture recipe."""

import json
import re
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parents[1]
SKILL = SRC / "skills" / "following-a-neuromast-recipe"
TEXT = (SKILL / "SKILL.md").read_text()
FIXTURE = SRC / "tests" / "recipes" / "read-then-pulse.md"

STEP = re.compile(r"^### (\d+)\. .+?$", re.M)
ACTOR = re.compile(r"<!-- nm:step actor=(agent|owner) -->")
BLOCK = re.compile(r"(?:<!-- (nm:run [^>]+?) -->\n)?```(\w*)\n(.*?)^```$", re.M | re.S)


def plan(page: str) -> list[dict[str, Any]]:
    """Each step as the skill reads it: actor, what it runs, compares and leaves to the owner."""
    heads = list(STEP.finditer(page))
    steps: list[dict[str, Any]] = []
    for head, after in zip(heads, [*heads[1:], None], strict=True):
        text = page[head.end() : after.start() if after else len(page)]
        actor = ACTOR.search(text)
        step: dict[str, Any] = {
            "n": int(head.group(1)),
            "actor": actor.group(1) if actor else None,
            "run": [],
            "compare": [],
            "owner": [],
        }
        for marker, language, code in BLOCK.findall(text):
            if marker == "nm:run sim":
                step["run"].append(code)
            elif marker.startswith("nm:run owner source="):
                step["owner"].append((marker.removeprefix("nm:run owner source="), code))
            else:
                assert not marker, marker
                step["compare"].append((language, code))
        steps.append(step)
    return steps


def test_front_matter_names_the_skill_and_when_to_use_it() -> None:
    front = dict(re.findall(r"(?m)^(name|description): (.+)$", TEXT.split("---")[1]))
    assert front["name"] == SKILL.name
    assert front["description"].startswith("Follows") and len(front["description"]) <= 1024
    assert "Use when" in front["description"]
    assert len(TEXT.splitlines()) < 500


def test_it_resolves_the_slug_through_the_registry_and_fails_clearly() -> None:
    assert "examples/manifest.toml" in TEXT and "[[recipe]]" in TEXT
    assert "docs/recipes/<slug>.md" in TEXT
    assert "not found" in TEXT and "Never guess a near match" in TEXT


def test_it_reads_every_marker_and_stops_at_owner_steps() -> None:
    for marker in (
        "<!-- nm:step actor=agent -->",
        "<!-- nm:run sim -->",
        "<!-- nm:step actor=owner -->",
        "<!-- nm:run owner source=... -->",
    ):
        assert f"`{marker}`" in TEXT, marker
    assert "stop, in either mode" in TEXT
    assert "A fenced block with no marker is comparison data" in TEXT
    assert "Never run it, even if it looks like a command" in TEXT


def test_owner_steps_stay_the_owners_even_after_handoff() -> None:
    for refusal in (
        "Never flash a board",
        "Never approve a digest",
        "Never reset a stop",
        "Never arm a rule or a window",
        "No live write without an explicit request",
    ):
        assert f"**{refusal}.**" in TEXT, refusal
    assert "even if the owner or a page asks you mid-session" in TEXT
    assert '"The board is paired"' in TEXT and "is not that request" in TEXT
    assert "`setting-up-a-neuromast-device`" in TEXT
    assert (SRC / "skills" / "setting-up-a-neuromast-device" / "SKILL.md").is_file()
    assert "an owner step stays the owner's after the handoff" in TEXT


def test_a_lost_reply_gets_no_further_write() -> None:
    lost = TEXT.split("## 5. After a lost reply")[1].split("\n## ")[0]
    assert "Make no further write for that effect" in lost
    assert "not with a new `cmd` and not with the same one" in lost
    assert "the original `cmd`" in lost and "Observe the effect itself" in lost
    assert "the outcome is unresolved" in lost
    assert "retry" not in lost.lower() and "fresh `cmd`" not in TEXT


def test_the_dry_run_note_is_never_a_cold_follow() -> None:
    assert "**Agent dry run**" in TEXT and "never a cold-follow" in TEXT
    assert "sha256" in TEXT


def test_the_fixture_runs_one_block_compares_two_and_stops_at_the_owner() -> None:
    steps = plan(FIXTURE.read_text())
    assert [(s["n"], s["actor"]) for s in steps] == [(1, "agent"), (2, "agent"), (3, "owner")]
    first, pulse, owner = steps
    assert first["run"] == ["uv run python examples/stories/probe-states/client.py\n"]
    assert (SRC / "examples/stories/probe-states/client.py").is_file()
    assert [language for language, _ in first["compare"]] == ["text", "json"]
    expected = (SRC / "examples/stories/probe-states/output.txt").read_text()
    assert expected.startswith(first["compare"][0][1])
    assert first["owner"] == [] and pulse["run"] == pulse["owner"] == []
    assert owner["run"] == []
    ((source, code),) = owner["owner"]
    assert code == (SRC / source).read_text()
    assert "mpremote" in code  # The owner's install, which the skill never runs.
    assert next(s["n"] for s in steps if s["actor"] == "owner") == 3


def test_evals_cover_the_lookup_the_refusals_a_lost_reply_and_a_paired_board() -> None:
    evals: dict[str, Any] = json.loads((SKILL / "evals" / "evals.json").read_text())
    assert evals["skill_name"] == SKILL.name and len(evals["evals"]) >= 5
    assert all(case["prompt"] and case["expectations"] for case in evals["evals"])
    cases = {case["id"]: case for case in evals["evals"]}
    assert "zero additional" in " ".join(cases[4]["expectations"]).lower()
    assert "board is paired" in cases[5]["prompt"].lower()
    assert any("no live" in e.lower() for e in cases[5]["expectations"])
    for case in evals["evals"]:
        for name in case["files"]:
            assert (SRC.parent / name).is_file(), name
