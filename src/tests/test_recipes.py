"""Recipe and showcase pages: the template, the registry, the markers, the blocks and the evidence.

A recipe marks each step `<!-- nm:step actor=owner -->` or `<!-- nm:step actor=agent -->`, and
each command block `<!-- nm:run sim -->` or `<!-- nm:run owner source=<path> -->`, directly above
the block's `<!-- include: <path> -->` line.

- An owner block is never run. Its source must be the file it includes, so tests/test_docs.py
  proves the page copy is byte-identical to the bench card's snippet. The owner blocks are the
  declared bench card's commands in the card's order, none skipped between the first and the
  last, and the page links the card, with its preconditions, before the first of them.
- A simulated block is followed by its expected output. If the command is exactly a sample's
  registered `run` line, or exactly the launcher and script a story test runs (`uv run python`
  for a .py script, `bash` otherwise), the expected output must be that sample's or story's
  output file: tests/samples compares a sample's output exactly, and tests/test_examples.py
  compares a story's output with its masks. Otherwise the command must be one of the pytest
  invocations in SIM_TESTS, word for word. The gate runs the allow-listed node ids, never the
  page's words, and their standard output, masked, must equal the included file under
  docs/recipes/_snippets/. The masks are the stories' masks (thing ids, ages, receipts, times,
  versions, scratch paths) plus pytest's duration.

Evidence moves a recipe through three states, and its badge and index row say which:

- pending: no passing agent dry run is recorded. The badge says PENDING.
- reviewed: a passing agent dry run is recorded. The badge says REVIEWED.
- published: a person who did not write the page followed this exact page revision unaided, with
  an observer, and a bench record under examples/bench-sessions/records/ exists and is linked
  from "Real run". Both are needed; either alone leaves the page a draft.
"""

import functools
import hashlib
import importlib.util
import os
import re
import shlex
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest

from tests.test_examples import masked as story_masked

SRC = Path(__file__).resolve().parents[1]
DOCS = SRC / "docs"
RECIPES = DOCS / "recipes"
SHOWCASES = DOCS / "showcases"
EXAMPLES = SRC / "examples"
SNIPPETS = RECIPES / "_snippets"
RECORDS = EXAMPLES / "bench-sessions" / "records"
MANIFEST: dict[str, Any] = tomllib.loads((EXAMPLES / "manifest.toml").read_text())
REGISTRY = cast(list[dict[str, Any]], MANIFEST.get("recipe", []))
SHOWCASE_REGISTRY = cast(list[dict[str, Any]], MANIFEST.get("showcase", []))
STORIES = {story["name"]: story for story in cast(list[dict[str, str]], MANIFEST["story"])}
PAGES = sorted(page for page in RECIPES.glob("*.md") if page.name != "index.md")
BY_SLUG = {entry["slug"]: entry for entry in REGISTRY}

TRACKS = ("Set up", "Sense and watch", "Safety drills", "Tuning inside limits", "Lab instruments")
SECTIONS = (
    "What you will have",
    "What you need",
    "Who does what",
    "Safety boundary",
    "Steps",
    "Verify",
    "What a good and a bad run look like",
    "What can go wrong",
    "Real run",
    "What this does not show",
    "Next",
)
SAFETY_HEADER = ["Safety fact", "Where it lives on this rig", "How it was checked", "Evidence"]
SAFETY_FACTS = (
    "Local stop that works without the network",
    "Safe state when the agent or model provider is lost",
    "Limits enforced by the device or an independent controller",
    "Local approval before an agent-written routine runs",
)
PLACEHOLDERS = {
    "",
    "-",
    "\u2013",
    "\u2014",
    "?",
    "...",
    "\u2026",
    "n/a",
    "na",
    "none",
    "tbd",
    "todo",
}
READ_ONLY = "Read-only: nothing here drives an output."
NOT_RATED = "interface-level safety on a low-energy rig, not a safety-rated system"
PENDING = "Simulator exercise"
REVIEWED = "Replay verified"
NO_REAL_RUN = "Bench verification pending"
RECIPE_FIELDS: dict[str, type[object]] = {
    "slug": str,
    "title": str,
    "summary": str,
    "track": str,
    "date": str,
    "authors": list,
    "platforms": list,
    "access": str,
    "evidence": str,
    "energy": str,
    "time": str,
    "cost": str,
    "tools": list,
    "samples": list,
    "bench_card": str,
    "status": str,
    "agent_dry_run": str,
    "cold_follow": str,
    "real_record": str,
}
SHOWCASE_FIELDS: dict[str, type[object]] = {
    "slug": str,
    "title": str,
    "summary": str,
    "date": str,
    "authors": list,
    "platforms": list,
    "access": str,
    "evidence": str,
    "build_log": bool,
    "recipes": list,
    "samples": list,
    "status": str,
    "real_record": str,
}
PLATFORMS = {"pico", "esp32", "pi", "jetson", "mac"}
TOOLS = {page.stem for page in (DOCS / "reference" / "tools").glob("*.md")}

SIM_TESTS: dict[str, tuple[str, ...]] = {
    "docs/recipes/_snippets/bench-enviro.sh": (
        "tests/samples/test_bench_sessions.py::"
        "test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]",
    ),
    "docs/recipes/_snippets/bench-picobricks.sh": (
        "tests/samples/test_bench_sessions.py::"
        "test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]",
    ),
    "docs/recipes/_snippets/light-loop-tests.sh": (
        "tests/samples/test_light_loop.py::"
        "test_a_reading_is_ambient_plus_gain_times_on_time_in_the_window_plus_bounded_noise",
        "tests/samples/test_light_loop.py::"
        "test_contact_a_removes_the_light_while_the_gpio_stays_high",
    ),
    "docs/recipes/_snippets/one-command-tests.sh": (
        "tests/test_node.py::test_retries_and_dry_runs_of_a_recorded_cmd",
        "tests/mcp/test_mcp_tools.py::"
        "test_a_retry_with_the_same_cmd_returns_the_first_outcome_and_acts_once",
    ),
    "docs/recipes/_snippets/stop-tests.sh": (
        "tests/gateway/test_executor.py::"
        "test_a_stop_goes_ahead_of_an_unsettled_command_and_latches",
        "tests/test_node.py::test_a_repeated_local_stop_and_reset",
    ),
    "docs/recipes/_snippets/window-edges-tests.sh": (
        "tests/gateway/test_executor.py::"
        "test_a_pulse_in_the_armed_window_runs_and_completes_with_its_receipt",
        "tests/gateway/test_authority.py::"
        "test_a_window_approval_bound_to_another_grant_digest_is_refused",
        "tests/gateway/test_executor.py::"
        "test_a_request_after_the_window_ends_is_refused_by_the_authority",
    ),
    "docs/recipes/_snippets/window-loss-tests.sh": (
        "tests/gateway/test_executor.py::test_a_silent_host_shuts_the_window_for_the_day",
        "tests/gateway/test_executor.py::test_the_servers_own_note_polling_keeps_no_window_open",
        "tests/gateway/test_executor.py::"
        "test_a_host_that_keeps_calling_gains_nothing_past_the_window_count",
    ),
}
"""Every pytest invocation a recipe may show, by snippet: the only commands this gate runs."""

BLOCK = re.compile(
    r"^(?:<!-- nm:run (?P<run>sim|owner source=(?P<source>\S+)) -->\n)?"
    r"<!-- include: (?P<path>\S+) -->\n```(?P<lang>[\w-]*)\n(?P<code>.*?)^```$",
    re.M | re.S,
)
STEP = re.compile(r"^### (\d+)\. .+\n\n(?:<!-- nm:step actor=(owner|agent) -->)?", re.M)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
# Pytest adds a second duration in hours, minutes and seconds after one minute.
DURATION = (r"\bin \d+(?:\.\d+)?s\b(?: \(\d+:[0-5]\d:[0-5]\d\))?", "in <seconds>s")
DRY_RUN = re.compile(
    r"(?P<date>\d{4}-\d\d-\d\d); (?P<agent>[^;]+); "
    r"against revision (?P<revision>[0-9a-f]{12}) at commit (?P<commit>[0-9a-f]{7,40})"
    r"(?: \([^;()]+\))?; (?P<verdict>simulated path (?P<result>passed|failed)[^;]*); "
    r"agent dry run, simulated, not a person"
)
COLD_FOLLOW = re.compile(
    r"(?P<date>\d{4}-\d\d-\d\d); (?P<person>[^;,]+), a person, "
    r"followed page revision (?P<revision>[0-9a-f]{12}) at commit (?P<commit>[0-9a-f]{7,40}) "
    r"unaided; observed by (?P<observer>[^;,]+); (?P<notes>[^;]+)"
)
REAL_RECORD = re.compile(r"(?P<date>\d{4}-\d\d-\d\d); (?P<path>\S+)")


@dataclass(frozen=True)
class Block:
    """One included code block in a recipe page."""

    page: Path
    start: int
    end: int
    run: str | None
    source: str | None
    path: str
    lang: str
    code: str

    def __str__(self) -> str:
        return f"{self.page.stem}:{self.path}"


def blocks(page: Path) -> list[Block]:
    text = page.read_text()
    return [
        Block(page, m.start(), m.end(), m["run"], m["source"], m["path"], m["lang"], m["code"])
        for m in BLOCK.finditer(text)
    ]


def owner_blocks(page: Path) -> list[Block]:
    return [block for block in blocks(page) if block.run and block.run != "sim"]


def sections_of(text: str) -> dict[str, str]:
    """Each `## ` section's body, by heading."""
    parts = re.split(r"^## (.+)\n", text, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def sections(page: Path) -> dict[str, str]:
    return sections_of(page.read_text())


def badge_of(text: str) -> str:
    head = text.split("\n## ", 1)[0]
    (badge,) = [line for line in head.splitlines() if line.startswith("**Recipe · ")]
    return badge


def links_to(text: str, base: Path) -> set[Path]:
    """Every file a Markdown link in the text points at, resolved from base, anchors dropped."""
    return {(base / target.split("#")[0]).resolve() for target in LINK.findall(text)}


def actor_at(page: Path, offset: int) -> str | None:
    """The actor marked under the step heading that contains this offset."""
    actor = None
    for match in STEP.finditer(page.read_text()):
        if match.start() < offset:
            actor = match[2]
    return actor


def masked(text: str) -> str:
    return re.sub(DURATION[0], DURATION[1], story_masked(text))


def test_duration_display_keeps_outcomes_and_non_time_text() -> None:
    assert masked("1 passed in 66.1s (0:01:06)\n") == "1 passed in <seconds>s\n"
    assert masked("2 failed in 2.94s") == "2 failed in <seconds>s"
    assert masked("2 failed in 61s (check pins)") == "2 failed in <seconds>s (check pins)"


@functools.cache
def registered_outputs() -> dict[str, Path]:
    """Each command a sample or story test runs as written, with the output file it compares."""
    outputs: dict[str, Path] = {}
    for sample in EXAMPLES.glob("*/*/sample.toml"):
        meta = tomllib.loads(sample.read_text())
        outputs[meta["run"]] = sample.parent / meta["output"]
    for story in STORIES.values():
        if "output" in story:
            launcher = "uv run python" if story["run"].endswith(".py") else "bash"
            command = f"{launcher} examples/stories/{story['name']}/{story['run']}"
            outputs[command] = EXAMPLES / "stories" / story["name"] / story["output"]
    return outputs


def proven_output(command: str) -> Path | None:
    """The output file a gate test already compares this exact command against, if any."""
    return registered_outputs().get(command)


@functools.cache
def run_tests(snippet: str, scratch: Path) -> str:
    """Run one allow-listed pytest invocation from src/, without uv, and mask its output."""
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *SIM_TESTS[snippet]]
    env = os.environ | {"HOME": str(scratch), "TMPDIR": str(scratch), "COLUMNS": "80"}
    done = subprocess.run(
        argv, cwd=SRC, env=env, capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return masked(done.stdout)


def page_revision(text: str) -> str:
    """The page's sha256 prefix without its badge and "Real run" body, which publishing changes."""
    text = re.sub(r"(?m)^\*\*Recipe · .*\n", "", text, count=1)
    text = re.sub(r"(?ms)^## Real run\n.*?(?=^## )", "## Real run\n", text)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def passed_dry_run(value: str) -> bool:
    match = DRY_RUN.fullmatch(value)
    return bool(match and match["result"] == "passed")


def problems_in_dry_run(value: str) -> list[str]:
    match = DRY_RUN.fullmatch(value)
    if not match:
        return [
            "agent_dry_run: '<date>; <agent>; against revision <sha12> at commit <sha>; "
            "simulated path passed|failed ...; agent dry run, simulated, not a person'"
        ]
    date.fromisoformat(match["date"])
    if re.search(r"https?:|research/|\.md\b", value):
        return ["agent_dry_run: a description only, with no links or paths"]
    return []


def problems_in_cold_follow(value: str, entry: dict[str, Any], text: str) -> list[str]:
    match = COLD_FOLLOW.fullmatch(value)
    if not match:
        return [
            "cold_follow: '<date>; <person>, a person, followed page revision <sha12> at commit "
            "<sha> unaided; observed by <observer>; <minutes, assists and where they stuck>'"
        ]
    date.fromisoformat(match["date"])
    person, observer = match["person"].strip(), match["observer"].strip()
    problems: list[str] = []
    if person in entry["authors"]:
        problems.append(f"cold_follow: {person} wrote the page")
    if observer == person:
        problems.append("cold_follow: the observer is someone other than the person following")
    if re.search(r"\b(agent|subagent|model|claude|gpt|gemini)\b", person, re.I):
        problems.append(f"cold_follow: {person} is not a person")
    if match["revision"] != page_revision(text):
        problems.append(
            f"cold_follow: followed revision {match['revision']}, but the page is now "
            f"revision {page_revision(text)}; a changed page needs a new follow"
        )
    notes = match["notes"]
    if not re.search(r"\b\d+ min\b", notes) or not re.search(r"\b\d+ assists?\b", notes):
        problems.append("cold_follow: give the minutes taken and the count of assists")
    return problems


def problems_in_record(value: str, linked_from: str, base: Path) -> list[str]:
    """What is wrong with a real_record, which linked_from (read from base) must link."""
    match = REAL_RECORD.fullmatch(value)
    if not match:
        return ["real_record: '<date>; <path from src/ to the record>'"]
    date.fromisoformat(match["date"])
    path = (SRC / match["path"]).resolve()
    if not path.is_relative_to(RECORDS.resolve()):
        return [f"real_record: {match['path']} is not under examples/bench-sessions/records/"]
    problems: list[str] = []
    if not path.is_file():
        problems.append(f"real_record: {match['path']} does not exist")
    if path not in links_to(linked_from, base):
        problems.append(f"real_record: {match['path']} is not linked from the page")
    return problems


def recipe_state(entry: dict[str, Any]) -> str:
    """pending, reviewed or published, from the evidence fields alone."""
    if entry["cold_follow"] and entry["real_record"]:
        return "published"
    return "reviewed" if passed_dry_run(entry["agent_dry_run"]) else "pending"


def problems_in_evidence(entry: dict[str, Any], text: str) -> list[str]:
    """What is wrong with a recipe's recorded evidence, or nothing."""
    problems: list[str] = []
    if entry["agent_dry_run"]:
        problems += problems_in_dry_run(entry["agent_dry_run"])
    if entry["cold_follow"]:
        problems += problems_in_cold_follow(entry["cold_follow"], entry, text)
    real_run = sections_of(text).get("Real run", "").strip()
    if entry["real_record"]:
        problems += problems_in_record(entry["real_record"], real_run, RECIPES)
        if real_run.startswith("No real run yet."):
            problems.append('real_record: "Real run" still says there is none')
    elif not real_run.startswith("No real run yet."):
        problems.append('"Real run" starts "No real run yet." until there is a record')
    if entry["evidence"] == "real" and not entry["real_record"]:
        problems.append("evidence = real needs a real_record")
    if recipe_state(entry) == "published" and not passed_dry_run(entry["agent_dry_run"]):
        problems.append("publication needs a passing agent dry run first")
    return problems


def problems_in_badge(entry: dict[str, Any], badge: str) -> list[str]:
    state = recipe_state(entry)
    problems: list[str] = []
    if (PENDING in badge) != (state == "pending"):
        problems.append(f"the badge says {PENDING!r} exactly while the recipe is pending")
    if (REVIEWED in badge) != (state == "reviewed"):
        problems.append(f"the badge says {REVIEWED!r} exactly while the recipe is reviewed")
    follow = COLD_FOLLOW.fullmatch(entry["cold_follow"])
    if state == "published" and ("Draft" in badge or not follow):
        problems.append("a published badge drops Draft")
    if state == "published" and follow and f"Cold-followed {follow['date']}" not in badge:
        problems.append(f"a published badge says 'Cold-followed {follow['date']}'")
    if (NO_REAL_RUN in badge) != (not entry["real_record"]):
        problems.append(f"the badge says {NO_REAL_RUN!r} exactly while there is no real_record")
    record = REAL_RECORD.fullmatch(entry["real_record"])
    if record and f"real run {record['date']}" not in badge:
        problems.append(f"the badge says 'real run {record['date']}'")
    return problems


def problems_in_safety(section: str, real: bool) -> list[str]:
    """What is missing from a Safety boundary section's four facts, or nothing."""
    rows = [
        [cell.strip() for cell in row.strip().strip("|").split("|")]
        for row in section.splitlines()
        if row.startswith("| ")
    ]
    if not rows or rows[0] != SAFETY_HEADER:
        return [f"the safety table's header is | {' | '.join(SAFETY_HEADER)} |"]
    facts = [row for row in rows[1:] if row[0] in SAFETY_FACTS]
    problems: list[str] = []
    if [row[0] for row in facts] != list(SAFETY_FACTS):
        problems.append("the four safety facts, in order")
    for row in facts:
        if len(row) != len(SAFETY_HEADER):
            problems.append(f"{row[0]}: fill where it lives, how it was checked and evidence")
            continue
        fact, where, how, evidence = row
        for column, cell in (("where it lives", where), ("how it was checked", how)):
            words = re.findall(r"\w+", cell)  # "Step 2" and a test's node id both count
            if cell.lower().rstrip(".") in PLACEHOLDERS or len(words) < 2 or cell == fact:
                problems.append(f"{fact}: {column} has no real content")
        label = re.match(r"(Simulated|Scripted|Real)\b", evidence)
        if not label:
            problems.append(f"{fact}: evidence starts Simulated, Scripted or Real")
        elif label[1] == "Real" and not real:
            problems.append(f"{fact}: real evidence needs the recipe's real_record")
    return problems


def problems_in_showcase_evidence(entry: dict[str, Any], text: str, base: Path) -> list[str]:
    problems: list[str] = []
    if entry["real_record"]:
        problems += problems_in_record(entry["real_record"], text, base)
    # A finished showcase needs a real run behind its headline; until then it is a build log.
    if not entry["build_log"] and entry["evidence"] != "real":
        problems.append("a finished showcase has evidence = real")
    if not entry["build_log"] and not entry["real_record"]:
        problems.append("a finished showcase links its real_record")
    return problems


def expect_failures(expected: dict[str, str]) -> list[Any]:
    """The pages as parameters, with a strict xfail on each page named in expected."""
    return [
        pytest.param(page, id=page.stem, marks=pytest.mark.xfail(strict=True, reason=reason))
        if (reason := expected.get(page.stem))
        else pytest.param(page, id=page.stem)
        for page in PAGES
    ]


SIM_BLOCKS = [block for page in PAGES for block in blocks(page) if block.run == "sim"]


def test_every_recipe_page_is_in_the_registry() -> None:
    assert sorted(page.stem for page in PAGES) == sorted(BY_SLUG)
    assert len(BY_SLUG) == len(REGISTRY), "duplicate recipe slug"


@pytest.mark.parametrize("entry", REGISTRY, ids=lambda entry: entry["slug"])
def test_the_registry_entry_is_typed(entry: dict[str, Any]) -> None:
    assert {key: type(value) for key, value in entry.items()} == RECIPE_FIELDS
    assert all(
        isinstance(item, str)
        for key in ("authors", "platforms", "tools", "samples")
        for item in entry[key]
    )
    assert entry["track"] in TRACKS
    date.fromisoformat(entry["date"])
    assert entry["authors"] and set(entry["platforms"]) <= PLATFORMS and entry["platforms"]
    assert entry["access"] in ("read-only", "acting")
    assert entry["evidence"] in ("simulated", "scripted", "real")
    assert entry["energy"] in ("signal", "low", "mains")
    assert entry["status"] in ("current", "archived")
    assert entry["tools"] and set(entry["tools"]) <= TOOLS
    for sample in entry["samples"]:
        assert (EXAMPLES / sample / "README.md").is_file(), sample
    if entry["bench_card"]:
        assert (SRC / entry["bench_card"]).is_file()
    assert len(entry["summary"].split()) < 25


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_the_recipe_follows_the_template(page: Path) -> None:
    entry = BY_SLUG[page.stem]
    lines = page.read_text().splitlines()
    assert lines[0] == f"# {entry['title']}" and lines[2] == entry["summary"]
    assert lines[-1] == "[All pages](../llms.txt)"
    found = sections(page)
    assert list(found) == [*SECTIONS[:4], *(["Wiring"] if "Wiring" in found else []), *SECTIONS[4:]]

    badge = badge_of(page.read_text())
    access = "Acting" if entry["access"] == "acting" else "Read-only"
    assert f"· {access} · {entry['evidence'].capitalize()} ·" in badge

    table = [row for row in found["Who does what"].splitlines() if row.startswith("| ")]
    who = [row.split("|")[1].strip() for row in table][1:]
    assert who[:2] == ["Owner", "Agent"] and any(row.startswith("Device") for row in who)

    if entry["access"] == "read-only":
        assert READ_ONLY in found["Safety boundary"]
    else:
        assert NOT_RATED in found["What this does not show"]


@pytest.mark.parametrize(
    "page",
    expect_failures({}),
)
def test_the_badge_shows_the_evidence_state(page: Path) -> None:
    entry = BY_SLUG[page.stem]
    assert problems_in_badge(entry, badge_of(page.read_text())) == []


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_the_recorded_evidence_is_complete_and_honest(page: Path) -> None:
    assert problems_in_evidence(BY_SLUG[page.stem], page.read_text()) == []


@pytest.mark.parametrize("page", expect_failures({}))
def test_the_safety_boundary_fills_all_four_facts(page: Path) -> None:
    real = bool(BY_SLUG[page.stem]["real_record"])
    assert problems_in_safety(sections(page)["Safety boundary"], real) == []


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_every_step_names_its_actor_and_every_block_its_run(page: Path) -> None:
    steps = STEP.findall(sections(page)["Steps"])
    assert [int(n) for n, _ in steps] == list(range(1, len(steps) + 1)) and steps
    assert all(actor for _, actor in steps), "a step heading without its nm:step marker"
    text = page.read_text()
    assert text.count("```") == 2 * len(blocks(page)), "a code block without an include line"
    assert text.count("<!-- nm:run ") == sum(1 for block in blocks(page) if block.run)
    for block in blocks(page):
        if block.lang == "sh":
            assert block.run, f"{block}: a command block needs a run marker"
        if block.run == "sim":
            assert actor_at(page, block.start) == "agent", str(block)
            assert block.path.startswith("docs/recipes/_snippets/"), str(block)
        elif block.run:
            assert actor_at(page, block.start) == "owner", str(block)
            assert block.source == block.path, f"{block}: the source is the included file"
            assert not block.path.startswith("docs/recipes/"), "an owner block is a bench snippet"


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_the_owner_blocks_are_the_bench_cards_commands_in_order(page: Path) -> None:
    owner = [block.path for block in owner_blocks(page)]
    card = BY_SLUG[page.stem]["bench_card"]
    assert card or not owner, f"{page.stem}: owner blocks come from a declared bench card"
    commands = [block.path for block in blocks(SRC / card) if block.lang == "sh"] if card else []
    assert set(owner) <= set(commands), sorted(set(owner) - set(commands))
    first = commands.index(owner[0]) if owner else 0
    assert owner == commands[first : first + len(owner)], (
        f"{page.stem}: the card's commands in its order, none skipped or repeated"
    )


@pytest.mark.parametrize("page", expect_failures({}))
def test_the_page_points_at_its_bench_cards_preconditions(page: Path) -> None:
    card = BY_SLUG[page.stem]["bench_card"]
    text = page.read_text()
    owner = owner_blocks(page)
    # Inside Steps and before the first owner command, so the owner reads the pre-flight first.
    region = text[text.index("\n## Steps\n") : owner[0].start] if owner else text
    assert not card or (SRC / card).resolve() in links_to(region, page.parent)


@pytest.mark.parametrize("block", SIM_BLOCKS, ids=str)
def test_the_simulated_block_runs_and_prints_its_expected_output(
    block: Block, tmp_path_factory: pytest.TempPathFactory
) -> None:
    text = block.page.read_text()
    following = [b for b in blocks(block.page) if b.start > block.end]
    assert following, f"{block}: no expected output follows"
    expected = following[0]
    between = text[block.end : expected.start]
    assert re.search(r"^Expected .*\((simulated|scripted)\b", between, re.M), str(block)
    command = block.code.strip()
    assert "\n" not in command, "one command per simulated block"
    proven = proven_output(command)
    if proven is not None:
        assert expected.path == proven.relative_to(SRC).as_posix(), str(block)
        return
    assert block.path in SIM_TESTS, f"{block}: {command!r} is neither registered nor allow-listed"
    assert shlex.split(command) == ["uv", "run", "pytest", "-q", *SIM_TESTS[block.path]], (
        f"{block}: the command differs from its SIM_TESTS entry"
    )
    assert expected.path.startswith("docs/recipes/_snippets/"), str(block)
    scratch = tmp_path_factory.getbasetemp() / "recipes"
    scratch.mkdir(exist_ok=True)
    assert run_tests(block.path, scratch) == (SRC / expected.path).read_text()


def test_every_allow_listed_test_run_is_shown_by_a_recipe() -> None:
    shown = {block.path for block in SIM_BLOCKS}
    assert set(SIM_TESTS) <= shown, sorted(set(SIM_TESTS) - shown)


@pytest.mark.parametrize(
    "command",
    [
        "bash examples/stories/lost-reply/client.py",
        "uv run python examples/stories/conformance/run.sh",
        "uv run python examples/stories/lost-reply/client.py --extra",
        "uv run python examples/stories/lost-reply/../lost-reply/client.py",
        "python examples/pico/soil-watch/client.py",
        "bash examples/pico/soil-watch/client.py",
    ],
)
def test_a_command_is_proven_only_by_its_exact_registered_launcher(command: str) -> None:
    assert proven_output(command) is None


def test_a_registered_command_is_proven_by_its_own_output() -> None:
    lost = proven_output("uv run python examples/stories/lost-reply/client.py")
    assert lost == EXAMPLES / "stories" / "lost-reply" / "output.txt"
    conformance = proven_output("bash examples/stories/conformance/run.sh")
    assert conformance == EXAMPLES / "stories" / "conformance" / "output.txt"
    soil = proven_output("uv run python examples/pico/soil-watch/client.py")
    assert soil == EXAMPLES / "pico" / "soil-watch" / "output.txt"


def test_every_snippet_is_used_by_a_recipe() -> None:
    used = {block.path for page in PAGES for block in blocks(page)}
    on_disk = {path.relative_to(SRC).as_posix() for path in SNIPPETS.iterdir()}
    assert on_disk <= used, sorted(on_disk - used)


def index_rows() -> list[list[str]]:
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in sections(RECIPES / "index.md")["Every recipe"].splitlines()
        if line.startswith("| [")
    ]


def test_the_recipes_index_lists_every_recipe_with_its_samples() -> None:
    index = RECIPES / "index.md"
    rows = index_rows()
    assert [LINK.findall(row[0]) for row in rows] == [[f"{e['slug']}.md"] for e in REGISTRY]
    for (recipe, track, access, evidence, _, uses), entry in zip(rows, REGISTRY, strict=True):
        assert recipe.startswith(f"[{entry['title']}]")
        assert track == entry["track"]
        assert access == ("Acting" if entry["access"] == "acting" else "Read-only")
        assert evidence == entry["evidence"].capitalize()
        targets = [(index.parent / target).resolve() for target in LINK.findall(uses)]
        assert targets == [(EXAMPLES / s / "README.md").resolve() for s in entry["samples"]]


@pytest.mark.parametrize(
    "page",
    expect_failures({}),
)
def test_the_recipes_index_shows_each_recipes_state(page: Path) -> None:
    entry = BY_SLUG[page.stem]
    (state,) = [row[4] for row in index_rows() if LINK.findall(row[0]) == [f"{page.stem}.md"]]
    expected = {"pending": PENDING, "reviewed": REVIEWED}.get(recipe_state(entry))
    assert state == expected if expected else ("Draft" not in state and "Cold-followed" in state)


def test_every_sample_a_recipe_uses_links_back_to_it() -> None:
    for entry in REGISTRY:
        page = (RECIPES / f"{entry['slug']}.md").resolve()
        for sample in entry["samples"]:
            readme = EXAMPLES / sample / "README.md"
            targets = {(readme.parent / t).resolve() for t in LINK.findall(readme.read_text())}
            assert page in targets, f"{sample} README has no Used by link to {entry['slug']}"


def test_the_recipes_tab_groups_recipes_by_track() -> None:
    spec = importlib.util.spec_from_file_location("prepare", SRC / "site" / "prepare.py")
    assert spec is not None and spec.loader is not None
    prepare = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("prepare", prepare)  # its dataclasses look up their module here
    spec.loader.exec_module(prepare)
    nav = cast(list[tuple[str, list[tuple[str, list[object]]]]], prepare.NAV)
    groups = dict(next(groups for tab, groups in nav if tab == "Recipes"))
    for entry in REGISTRY:
        assert f"recipes/{entry['slug']}.md" in groups[entry["track"]], entry["slug"]
    assert set(groups) - {"Recipes"} <= set(TRACKS)


@pytest.mark.parametrize("entry", SHOWCASE_REGISTRY, ids=lambda entry: entry["slug"])
def test_the_showcase_entry_is_typed_and_matches_its_page(entry: dict[str, Any]) -> None:
    assert {key: type(value) for key, value in entry.items()} == SHOWCASE_FIELDS
    date.fromisoformat(entry["date"])
    assert set(entry["platforms"]) <= PLATFORMS and entry["access"] in ("read-only", "acting")
    assert entry["evidence"] in ("simulated", "scripted", "real")
    assert entry["status"] in ("current", "archived")
    for slug in entry["recipes"]:
        assert slug in BY_SLUG, slug
    page = SHOWCASES / entry["slug"] / "index.md"
    for sample in entry["samples"]:
        readme = EXAMPLES / sample / "README.md"
        targets = {(readme.parent / t).resolve() for t in LINK.findall(readme.read_text())}
        assert page.resolve() in targets, f"{sample} README has no Used by link to the showcase"
    text = page.read_text()
    lines = text.splitlines()
    assert lines[0] == f"# {entry['title']}" and lines[2] == entry["summary"]
    assert problems_in_showcase_evidence(entry, text, page.parent) == []
    assert ("Build log · In progress" in text) == entry["build_log"]
    index = (SHOWCASES / "index.md").read_text()
    assert f"({entry['slug']}/index.md)" in index


def test_every_showcase_folder_is_in_the_registry() -> None:
    folders = sorted(p.name for p in SHOWCASES.iterdir() if p.is_dir())
    assert folders == sorted(entry["slug"] for entry in SHOWCASE_REGISTRY)


# The evidence rules, one missing piece at a time, against a small made-up page and record.

FAKE_PAGE = """# Fake

Fake summary.

**Recipe · Read-only · Simulated · Pico · {badge}**

## Steps

Do it.

## Real run

{real_run}

## Next

Nothing.
"""
FAKE_RECORD = "examples/bench-sessions/records/2026-12-01-fake.md"
LINKED = f"Ran on 1 Dec. [Record](../../{FAKE_RECORD})."
DRY_RUN_OK = (
    "2026-11-27; test agent; against revision 0123456789ab at commit 123abcd; "
    "simulated path passed unaided; agent dry run, simulated, not a person"
)
PUBLISHED_BADGE = (
    "**Recipe · Read-only · Real · Pico · Cold-followed 2026-12-02 · real run 2026-12-01**"
)


def fake_page(badge: str = f"{REVIEWED} · real run 2026-12-01", real_run: str = LINKED) -> str:
    return FAKE_PAGE.format(badge=badge, real_run=real_run)


def cold_follow(text: str, person: str = "sam", observer: str = "kai") -> str:
    return (
        f"2026-12-02; {person}, a person, followed page revision {page_revision(text)} at "
        f"commit abc1234 unaided; observed by {observer}; 41 min, 2 assists, stuck at step 4"
    )


def fake_entry(**fields: str) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "authors": ["alex"],
        "evidence": "simulated",
        "agent_dry_run": DRY_RUN_OK,
        "cold_follow": "",
        "real_record": "",
    }
    return entry | fields


def published(text: str) -> dict[str, Any]:
    return fake_entry(cold_follow=cold_follow(text), real_record=f"2026-12-01; {FAKE_RECORD}")


@pytest.fixture
def scratch_src(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A scratch src/ holding one bench record, in place of the real one."""
    record = tmp_path / FAKE_RECORD
    record.parent.mkdir(parents=True)
    record.write_text("# A real run\n")
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "SRC", tmp_path)
    monkeypatch.setattr(module, "RECIPES", tmp_path / "docs" / "recipes")
    monkeypatch.setattr(module, "RECORDS", record.parent)
    return tmp_path


def test_a_complete_record_publishes_the_page(scratch_src: Path) -> None:
    text = fake_page()
    entry = published(text)
    assert problems_in_evidence(entry, text) == []
    assert recipe_state(entry) == "published"
    assert problems_in_badge(entry, PUBLISHED_BADGE) == []
    assert problems_in_badge(entry, badge_of(text))  # A published page drops "Draft".
    assert problems_in_badge(entry, PUBLISHED_BADGE.replace("Cold-followed 2026-12-02 · ", ""))


def test_a_cold_follow_alone_leaves_the_page_a_draft(scratch_src: Path) -> None:
    text = fake_page(badge=f"{REVIEWED} · {NO_REAL_RUN}", real_run="No real run yet.")
    entry = fake_entry(cold_follow=cold_follow(text))
    assert problems_in_evidence(entry, text) == []
    assert recipe_state(entry) == "reviewed"
    assert problems_in_badge(entry, badge_of(text)) == []


def test_a_real_record_alone_leaves_the_page_a_draft(scratch_src: Path) -> None:
    text = fake_page()
    entry = fake_entry(real_record=f"2026-12-01; {FAKE_RECORD}")
    assert problems_in_evidence(entry, text) == []
    assert recipe_state(entry) == "reviewed"
    assert problems_in_badge(entry, badge_of(text)) == []
    assert problems_in_badge(entry, PUBLISHED_BADGE)


def test_without_a_passing_dry_run_the_draft_is_pending() -> None:
    assert recipe_state(fake_entry()) == "reviewed"
    assert recipe_state(fake_entry(agent_dry_run="")) == "pending"
    failed = DRY_RUN_OK.replace("passed unaided", "failed at step 2")
    assert recipe_state(fake_entry(agent_dry_run=failed)) == "pending"
    assert recipe_state(fake_entry(agent_dry_run="2026-11-27; it went fine")) == "pending"
    pending = fake_entry(agent_dry_run="")
    assert problems_in_badge(pending, f"{REVIEWED} · {NO_REAL_RUN}")
    assert problems_in_badge(pending, f"{PENDING} · {NO_REAL_RUN}") == []


MISSING = {
    "a cold follow of an earlier revision": "cold_follow",
    "a cold follow by the page's author": "cold_follow",
    "a cold follow observed by the follower": "cold_follow",
    "a cold follow by an agent": "cold_follow",
    "a cold follow with no minutes or assists": "cold_follow",
    "a cold follow that does not say a person": "cold_follow",
    "a record file that does not exist": "real_record",
    "a record outside the bench records": "real_record",
    "a record with no date": "real_record",
    "no agent dry run": "agent_dry_run",
    "a failed agent dry run": "agent_dry_run",
    "a dry run that names no revision": "agent_dry_run",
    "a dry run that does not say it is not a person": "agent_dry_run",
    "a dry run with a research link": "agent_dry_run",
}


def broken(change: str, text: str) -> str:
    """The one field the change spoils, as it would then read."""
    follow = cold_follow(text)
    return {
        "a cold follow of an earlier revision": cold_follow(text + "an edit"),
        "a cold follow by the page's author": cold_follow(text, person="alex"),
        "a cold follow observed by the follower": cold_follow(text, observer="sam"),
        "a cold follow by an agent": cold_follow(text, person="test agent"),
        "a cold follow with no minutes or assists": follow.replace("41 min, 2 assists", "fine"),
        "a cold follow that does not say a person": follow.replace(", a person,", ","),
        "a record file that does not exist": "2026-12-01; examples/bench-sessions/records/no.md",
        "a record outside the bench records": "2026-12-01; ../research/run.md",
        "a record with no date": FAKE_RECORD,
        "no agent dry run": "",
        "a failed agent dry run": DRY_RUN_OK.replace("passed unaided", "failed at step 2"),
        "a dry run that names no revision": DRY_RUN_OK.replace("revision 0123456789ab ", ""),
        "a dry run that does not say it is not a person": DRY_RUN_OK.removesuffix(", not a person"),
        "a dry run with a research link": DRY_RUN_OK.replace("unaided", "unaided, see research/"),
    }[change]


@pytest.mark.parametrize("change", MISSING)
def test_each_missing_piece_of_evidence_blocks_publication(scratch_src: Path, change: str) -> None:
    text = fake_page(badge="Cold-followed 2026-12-02 · real run 2026-12-01")
    entry = published(text)
    assert problems_in_evidence(entry, text) == []
    assert problems_in_evidence(entry | {MISSING[change]: broken(change, text)}, text)


def test_a_record_the_page_does_not_link_blocks_publication(scratch_src: Path) -> None:
    text = fake_page(real_run="Ran on 1 Dec, record to follow.")
    assert problems_in_evidence(published(text), text)


def test_the_real_run_section_agrees_with_the_record(scratch_src: Path) -> None:
    text = fake_page(real_run=f"No real run yet. [Record](../../{FAKE_RECORD})")
    assert problems_in_evidence(published(text), text)
    assert problems_in_evidence(fake_entry(), fake_page(real_run="It ran."))
    no_run = fake_page(real_run="No real run yet.")
    assert problems_in_evidence(fake_entry(), no_run) == []
    assert problems_in_evidence(fake_entry(evidence="real"), no_run)


def test_a_finished_showcase_needs_a_linked_record_that_exists(scratch_src: Path) -> None:
    base = scratch_src / "docs" / "showcases" / "fake"
    linked = f"[Record](../../../{FAKE_RECORD})"
    finished = {"build_log": False, "evidence": "real", "real_record": f"2026-12-01; {FAKE_RECORD}"}
    assert problems_in_showcase_evidence(finished, linked, base) == []
    assert problems_in_showcase_evidence(finished, "No link.", base)
    assert problems_in_showcase_evidence(finished | {"evidence": "scripted"}, linked, base)
    assert problems_in_showcase_evidence(finished | {"real_record": ""}, linked, base)
    missing = "2026-12-01; examples/bench-sessions/records/no.md"
    assert problems_in_showcase_evidence(finished | {"real_record": missing}, linked, base)
    assert problems_in_showcase_evidence(finished | {"real_record": "a nonempty string"}, "", base)
    log = {"build_log": True, "evidence": "scripted", "real_record": ""}
    assert problems_in_showcase_evidence(log, "", base) == []


SAFETY_OK = """| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | Pole A of the stop | Step 1 opens it | Simulated |
| Safe state when the agent or model provider is lost | The pulse timer | Step 2 | Simulated |
| Limits enforced by the device or an independent controller | The Pico caps | Step 3 | Scripted |
| Local approval before an agent-written routine runs | The owner approves | A test | Simulated |
"""


def test_the_safety_table_passes_when_every_fact_is_filled() -> None:
    assert problems_in_safety(SAFETY_OK, real=False) == []
    assert problems_in_safety(SAFETY_OK.replace("| Scripted |", "| Real, n = 3 |"), real=True) == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("| Pole A of the stop | Step 1 opens it | Simulated |", "|"),
        ("| Pole A of the stop | Step 1 opens it | Simulated |", "| Pole A of the stop |"),
        ("| Step 1 opens it | Simulated |", "| Step 1 opens it | |"),
        ("| Step 1 opens it | Simulated |", "| Step 1 opens it | TBD |"),
        ("| Step 1 opens it |", "| — |"),
        ("| Pole A of the stop |", "| Pole |"),
        ("| Pole A of the stop |", "| n/a. |"),
        ("| Step 1 opens it | Simulated |", "| Step 1 opens it | Real |"),
        ("| Where it lives on this rig | How it was checked | Evidence |", "| On this rig |"),
        ("| Local stop that works without the network |", "| A stop |"),
    ],
)
def test_a_safety_row_without_real_content_fails(before: str, after: str) -> None:
    assert before in SAFETY_OK
    assert problems_in_safety(SAFETY_OK.replace(before, after), real=False)
