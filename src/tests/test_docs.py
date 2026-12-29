"""The docs: code from disk, generated files current, no banned phrase, every page findable."""

import json
import re
import subprocess
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream

import neuromast

SRC = Path(__file__).resolve().parents[1]
DOCS = SRC / "docs"
REFERENCE = DOCS / "reference"
PAGES = sorted(
    [
        SRC / "README.md",
        *SRC.glob("REVIEW.md"),
        SRC / "CHANGELOG.md",
        *DOCS.rglob("*.md"),
        *(SRC / "examples").rglob("*.md"),
        *(SRC / "skills").rglob("*.md"),
    ]
)
WRITTEN = [page for page in PAGES if REFERENCE not in page.parents]
"""Pages people write; the rest are generated and checked for drift instead."""
DOC_PAGES = sorted([SRC / "README.md", *DOCS.rglob("*.md")])
TUTORIALS = [DOCS / "quickstart.md", *sorted((DOCS / "tutorials").glob("*.md"))]
SAMPLES = sorted((SRC / "examples").glob("*/*/sample.toml"))
IDS = [str(page.relative_to(SRC)) for page in PAGES]
WRITTEN_IDS = [str(page.relative_to(SRC)) for page in WRITTEN]

FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
INCLUDE = re.compile(r"<!-- include: (\S+) -->\n```[\w-]*\n(.*?)^```$", re.M | re.S)
CODE = re.compile(r"^```.*?^```$|`[^`\n]*`", re.M | re.S)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
CITED_TEST = re.compile(r"`(tests/[\w/]+\.py)::(test_\w+)`")
BANNED = (
    "seamless",
    "robust",
    "powerful",
    "cutting-edge",
    "leverage",
    "unlock",
    "empower",
    "supercharge",
    "effortless",
    "simply",
    "delve",
    "it's worth noting",
    "game-changing",
    "production-ready",
    "agentic",
    "mhs compatible",
    "aup compliant",
)
LATIN = re.compile(r"\b(e\.g\.|i\.e\.|etc\.)")


def prose(text: str) -> str:
    """The text without code blocks, inline code or HTML comments."""
    return re.sub(r"<!--.*?-->", "", CODE.sub("", text), flags=re.S)


def blocks(text: str) -> int:
    """How many fenced code blocks a page holds, at any indent, with backticks or tildes.

    A block closes only on a fence of its own character, at least as long and with nothing
    after it, so a shorter or different fence inside it is part of its code.
    """
    count, opened = 0, ""
    for line in text.splitlines():
        if not (fence := FENCE.match(line)):
            continue
        mark, rest = fence.groups()
        if not opened:
            if mark[0] == "`" and "`" in rest:
                continue  # a backtick fence's info string has no backtick
            count, opened = count + 1, mark
        elif mark[0] == opened[0] and len(mark) >= len(opened) and not rest.strip():
            opened = ""
    return count


def body(page: Path) -> str:
    """A page without YAML front matter."""
    text = page.read_text()
    return re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)


@pytest.mark.parametrize("page", PAGES, ids=IDS)
def test_every_code_block_is_included_from_disk(page: Path) -> None:
    text = page.read_text()
    included = INCLUDE.findall(text)
    assert blocks(text) == len(included), "a code block has no include line"
    for path, code in included:
        assert code == (SRC / path).read_text(), f"{path} differs from its copy in the page"


def test_generated_files_are_current() -> None:
    done = subprocess.run(
        [sys.executable, "scripts/reference.py", "--check"],
        cwd=SRC,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_cli_reference_labels_simulator_inputs_and_preserves_fleet_limits() -> None:
    page = (REFERENCE / "cli.md").read_text()
    serve, sim = page.split("## neuromast sim\n")
    for option in ("--soil", "--local-stop", "--lose-reply", "--tick"):
        row = next(line for line in serve.splitlines() if line.startswith(f"| `{option}"))
        assert "Scripted input for `--sim`." in row
        row = next(line for line in sim.splitlines() if line.startswith(f"| `{option}"))
        assert "Scripted input." in row
    assert "| `--interval INTERVAL` | Seconds between cycles, 10 to 1800, default 60 |" in page
    assert "| `--port PORT` | Loopback Ollama port, default 11434 |" in page
    assert "| `--limit LIMIT` | Event count, 1 to 50, default 10 |" in page


def test_tool_summaries_keep_placeholders_out_of_raw_html() -> None:
    tools = REFERENCE / "tools"
    for page in tools.glob("nm_*.md"):
        summary = page.read_text().split("## Summary\n")[1].split("\n## ")[0]
        assert not re.search(r"<\w+>", prose(summary)), page
        if page.stem == "nm_request":
            for token in ("<thing>/<ref>", "<thing>/<domain>", "<thing>/all"):
                assert f"`{token}`" in summary
        if page.stem == "nm_routine":
            assert "`value:<name>`" in summary


@pytest.mark.parametrize("page", PAGES, ids=IDS)
def test_no_banned_phrase_or_latin_abbreviation(page: Path) -> None:
    text = prose(page.read_text()).lower()
    assert [phrase for phrase in BANNED if phrase in text] == []
    assert LATIN.findall(text) == []


@pytest.mark.parametrize("page", PAGES, ids=IDS)
def test_headings_have_no_colon_or_code_font(page: Path) -> None:
    lines = re.sub(r"^```.*?^```$", "", body(page), flags=re.M | re.S).splitlines()
    headings = [line for line in lines if line.startswith("#")]
    assert [h for h in headings if ":" in h or "`" in h] == []


@pytest.mark.parametrize("page", [p for p in PAGES if p.name != "SKILL.md"], ids=str)
def test_a_page_opens_with_its_title_and_one_sentence(page: Path) -> None:
    lines = page.read_text().splitlines()
    assert lines[0].startswith("# ") and lines[1] == ""
    summary = lines[2]
    assert summary.endswith(".") and not re.search(r"\.\s+[A-Z`]", summary), summary


LINKED = [p for p in PAGES if p.parent != SRC and SRC / "skills" not in p.parents]
LINKED.append(SRC / "README.md")
"""Pages that link to llms.txt; a skill is installed elsewhere, so it links nowhere outside."""


@pytest.mark.parametrize("page", LINKED, ids=str)
def test_a_page_links_to_llms_txt(page: Path) -> None:
    assert "llms.txt" in page.read_text()


def test_llms_txt_lists_every_page_with_its_summary() -> None:
    text = (DOCS / "llms.txt").read_text()
    lines = text.splitlines()
    assert lines[0].startswith("# ") and lines[2].startswith("> ")
    for heading in ("Tutorials", "How-to guides", "Reference", "Concepts"):
        assert f"## {heading}" in lines
    items = re.findall(r"^- \[[^\]]+\]\(([^)]+)\): (.+)$", text, re.M)
    entries = dict(items)
    assert len(entries) == len(items), "duplicate llms.txt entry"
    expected = [
        str(p.relative_to(DOCS)) if p.is_relative_to(DOCS) else "../README.md" for p in DOC_PAGES
    ]
    assert sorted(entries) == sorted(expected)
    for path, sentence in entries.items():
        assert sentence == (DOCS / path).read_text().splitlines()[2], path


@pytest.mark.parametrize("page", PAGES, ids=IDS)
def test_every_relative_link_resolves(page: Path) -> None:
    for target in LINK.findall(prose(page.read_text())):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        path = target.partition("#")[0]
        assert (page.parent / path).exists(), target


PUBLIC_PAGES = sorted([SRC / "README.md", *DOCS.rglob("*.md"), DOCS / "llms.txt"])
"""Pages the docs site or the main repository may publish."""
STAGING_ONLY = (
    "src/notes/",
    "research/",
    "archive/",
    "design/context/",
    "design/v0.3/",
    "design/v0.4/",
    "HANDOFF.md/",
    "AGENTS.md/",
    "CLAUDE.md/",
)
"""Paths that stay in staging, relative to the repository root (a file ends in a slash here)."""


@pytest.mark.parametrize("page", PUBLIC_PAGES, ids=[str(p.relative_to(SRC)) for p in PUBLIC_PAGES])
def test_no_docs_link_reaches_a_staging_only_path(page: Path) -> None:
    """A public page never links into src/notes/, a staging-only folder or the staging repo."""
    text = page.read_text() if page.suffix == ".txt" else prose(page.read_text())
    for target in LINK.findall(text):
        assert "-staging/" not in target, target
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        resolved = (page.parent / target.partition("#")[0]).resolve()
        assert resolved.is_relative_to(SRC.parent), f"{target} leaves the repository"
        path = resolved.relative_to(SRC.parent).as_posix() + "/"
        assert not path.startswith(STAGING_ONLY), f"{target} reaches a staging-only path"


def test_all_docs_are_within_two_links_of_home() -> None:
    known = set(DOC_PAGES)
    reached = {DOCS / "index.md"}
    for _ in range(2):
        reached |= {
            (page.parent / target.partition("#")[0]).resolve()
            for page in reached
            for target in LINK.findall(prose(body(page)))
        } & known
    assert reached == known


def test_home_links_directly_to_tutorials_and_the_samples_index() -> None:
    targets = LINK.findall(prose((DOCS / "index.md").read_text()))
    assert {str(page.relative_to(DOCS)) for page in TUTORIALS} <= set(targets)
    assert "samples.md" in targets


def test_samples_index_matches_every_sample_manifest() -> None:
    index = DOCS / "samples.md"
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in index.read_text().splitlines()
        if line.startswith("| [")
    ]
    manifests = {path.parent: tomllib.loads(path.read_text()) for path in SAMPLES}
    seen: set[Path] = set()
    tutorials = {"pico": "first-pico", "esp32": "first-esp32", "jetson": "first-edge-model"}
    for sample, shows, access, evidence, tutorial, card in rows:
        (readme_target,) = LINK.findall(sample)
        readme = (index.parent / readme_target).resolve()
        folder = readme.parent
        assert readme.name == "README.md" and folder not in seen, sample
        seen.add(folder)
        entry = manifests[folder]
        assert sample.startswith(f"[{entry['name']}]"), sample
        assert shows == entry["shows"], sample
        assert access == ("Acting" if entry["acts"] else "Read-only"), sample
        label, _, real_run = evidence.partition(" · ")
        assert label == entry["label"].capitalize(), sample
        if "results.real.json" in entry.get("results", []):
            (result_target,) = LINK.findall(real_run)
            assert (index.parent / result_target).resolve() == folder / "results.real.json", sample
        else:
            assert not real_run, sample
        assert LINK.findall(tutorial) == [f"tutorials/{tutorials[entry['family']]}.md"], sample
        if entry["family"] == "jetson":
            assert card == "—", sample
        else:
            (card_target,) = LINK.findall(card)
            assert card_target.startswith("../examples/"), sample
    assert seen == manifests.keys(), sorted(manifests.keys() - seen)


@pytest.mark.parametrize(
    ("tutorial", "family", "exercises"),
    [
        ("first-pico", "pico", ("enviro-monitor", "soil-watch", "led-pulse-with-stop")),
        ("first-esp32", "esp32", ("room-sensor", "c3-button-led")),
        ("first-edge-model", "jetson", ("detect-objects", "zero-shot-shelf", "local-search")),
    ],
)
def test_tutorial_reuses_sample_commands_and_outputs(
    tutorial: str, family: str, exercises: tuple[str, ...]
) -> None:
    text = (DOCS / "tutorials" / f"{tutorial}.md").read_text()
    includes = dict(INCLUDE.findall(text))
    previous = -1
    for name in exercises:
        folder = SRC / "examples" / family / name
        entry = tomllib.loads((folder / "sample.toml").read_text())
        command = text.index(f"`{entry['run']}`")
        assert command > previous, name
        previous = command
        assert (folder / entry["output"]).relative_to(SRC).as_posix() in includes


def test_esp32_tutorial_uses_the_firmware_platform_comparison() -> None:
    path = "firmware/esp32/README.md"
    firmware = (SRC / path).read_text()
    comparison = firmware.split("## Pico and ESP32: what differs\n\n")[1].split("\n\n## ")[0]
    tutorial = (DOCS / "tutorials/first-esp32.md").read_text()
    assert f"<!-- include-table: {path} -->\n{comparison}\n\n" in tutorial


class FigureImages(HTMLParser):
    """Collect inline pictures' images and theme sources."""

    def __init__(self) -> None:
        super().__init__()
        self.images: list[dict[str, str | None]] = []
        self.sources: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "img":
            self.images.append(dict(attrs))
        if tag == "source":
            self.sources.append(dict(attrs))


def test_every_figure_is_embedded_with_its_manifest_alt_text() -> None:
    figures = DOCS / "figures"
    manifest = json.loads((figures / "figures.json").read_text())["figures"]
    by_image = {figures / item["light"]: item for item in manifest}
    embedded: set[tuple[Path, Path]] = set()
    root = SRC.parent / "README.md"
    for page in [*([root] if root.is_file() else []), *PAGES]:
        parser = FigureImages()
        parser.feed(CODE.sub("", page.read_text()))
        dark_sources = {
            (page.parent / (source.get("srcset") or "")).resolve()
            for source in parser.sources
            if source.get("media") == "(prefers-color-scheme: dark)"
        }
        for image in parser.images:
            source = (page.parent / (image.get("src") or "")).resolve()
            if source.is_relative_to(figures):
                assert source.is_file() and source in by_image, (page, source)
                item = by_image[source]
                assert image.get("alt") == item["alt"], (page, source)
                dark = figures / item["dark"]
                assert dark.is_file() and dark in dark_sources, (page, dark)
                embedded.add((page, source))
    expected = {
        ((DOCS / page).resolve(), source)
        for source, item in by_image.items()
        for page in item["pages"]
    }
    # A source-only archive ships the package README. Its diagram must
    # still match exactly. A complete repository also requires the root
    # copy, even if that file alone was accidentally deleted.
    if not any((SRC.parent / name).exists() for name in ("README.md", ".github", "design")):
        for page, source in expected.copy():
            if page == root:
                assert (SRC / "README.md", source) in embedded
                expected.remove((page, source))
    assert expected <= embedded, sorted(expected - embedded)
    assert by_image.keys() == {source for _, source in embedded}


@pytest.mark.parametrize("page", TUTORIALS, ids=lambda page: page.stem)
def test_tutorial_declares_its_mode(page: Path) -> None:
    assert re.search(r"^\*\*Status\.\*\* (Simulated|Scripted)\b", body(page), re.M)


SNIPPETS = DOCS / "_snippets"


def test_the_readme_command_prints_a_fresh_fact() -> None:
    done = subprocess.run(
        ["sh", "-e", str(SNIPPETS / "first_fact.sh")],
        cwd=SRC,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    output = re.sub(r"(urn:nm:thing:)[a-f0-9]+(/soil_raw)", r"\1<id>\2", done.stdout)
    assert output == (SNIPPETS / "first_fact.txt").read_text()


@pytest.mark.parametrize(
    ("module", "output"),
    [
        ("docs._snippets.read_stdio", "read_stdio.txt"),
        ("docs._snippets.watch_and_wake", "watch_and_wake.txt"),
        ("docs._snippets.approve_routine", "approve_routine.txt"),
        ("docs._snippets.claude_launch_failure", "claude_launch_failure.txt"),
        ("docs._snippets.scorecard_smoke", "scorecard_smoke.txt"),
    ],
)
def test_documented_simulation_prints_its_checkpoints(module: str, output: str) -> None:
    done = subprocess.run(
        [sys.executable, "-m", module],
        cwd=SRC,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert done.stdout == (SNIPPETS / output).read_text()


def test_documented_board_profile_builds_and_vector_replay() -> None:
    done = subprocess.run(
        ["sh", str(SNIPPETS / "build_board_profiles.sh")],
        cwd=SRC,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert done.stdout == (SNIPPETS / "build_board_profiles.txt").read_text()


def test_documented_onboarding_commands_match_the_operator_readme() -> None:
    readme = SRC / "evals/onboarding/README.md"
    commands = re.findall(r"^uv run python -m evals\.onboarding .+$", readme.read_text(), re.M)
    assert (SNIPPETS / "scorecard_commands.sh").read_text().splitlines() == commands[:5]


@pytest.mark.anyio
async def test_the_http_guide_reads_a_fact_with_the_read_token(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    async with await anyio.open_process(
        [
            sys.executable,
            "-m",
            "neuromast.cli",
            "serve",
            "--sim",
            "--http",
            "127.0.0.1:0",
            "--home",
            str(home),
        ],
        cwd=SRC,
        stderr=subprocess.PIPE,
    ) as server:
        assert server.stderr is not None
        stderr = BufferedByteReceiveStream(server.stderr)
        with anyio.fail_after(30):
            line = await stderr.receive_until(b"\n", 4096)
            while b"Streamable HTTP on " not in line:
                line = await stderr.receive_until(b"\n", 4096)
            url = line.decode().rpartition(" ")[2]
            done = await anyio.run_process(
                [sys.executable, str(SNIPPETS / "read_http.py"), url, str(home)],
                cwd=SRC,
            )
        server.terminate()
        with anyio.fail_after(10):
            await server.wait()
    assert done.stdout.decode() == (SNIPPETS / "read_stdio.txt").read_text()


@pytest.mark.parametrize("page", WRITTEN, ids=WRITTEN_IDS)
def test_every_cited_test_exists(page: Path) -> None:
    for path, name in CITED_TEST.findall(page.read_text()):
        assert f"def {name}(" in (SRC / path).read_text(), f"{path}::{name}"


def test_sentences_average_under_18_words() -> None:
    sentences: list[str] = []
    for page in WRITTEN:
        text = prose(body(page))
        lines = [line for line in text.splitlines() if not line.startswith(("#", "|", "["))]
        flat = " ".join(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", line) for line in lines)
        flat = re.sub(r"\]\([^)]*\)", "]", flat)
        sentences += [s for s in re.split(r"(?<=[.!?])\s+", flat) if len(s.split()) > 1]
    mean = sum(len(s.split()) for s in sentences) / len(sentences)
    assert mean < 18, f"mean {mean:.1f} words over {len(sentences)} sentences"


def test_one_version_in_the_package_server_json_and_changelog() -> None:
    project = tomllib.loads((SRC / "pyproject.toml").read_text())["project"]
    server: dict[str, Any] = json.loads((SRC / "server.json").read_text())
    package = server["packages"][0]
    assert neuromast.__version__ == project["version"] == server["version"] == package["version"]
    assert f"## {project['version']}" in (SRC / "CHANGELOG.md").read_text()
    assert package["identifier"] == project["name"] and package["registryType"] == "pypi"
    assert package["transport"] == {"type": "stdio"}


def test_server_json_matches_the_readme_mcp_name() -> None:
    server: dict[str, Any] = json.loads((SRC / "server.json").read_text())
    assert re.fullmatch(r"[a-z0-9.-]+\.[a-z]+/[A-Za-z0-9._-]+", server["name"])
    assert len(server["description"]) <= 100
    assert f"mcp-name: {server['name']}" in (SRC / "README.md").read_text()


def test_the_setup_skill_is_complete() -> None:
    skill = SRC / "skills" / "setting-up-a-neuromast-device"
    text = (skill / "SKILL.md").read_text()
    front = dict(re.findall(r"(?m)^(name|description): (.+)$", text.split("---")[1]))
    assert front["name"] == skill.name
    assert front["description"].startswith("Sets up") and len(front["description"]) <= 1024
    assert "Use when" in front["description"]
    assert len(text.splitlines()) < 500
    evals: dict[str, Any] = json.loads((skill / "evals" / "evals.json").read_text())
    assert evals["skill_name"] == skill.name and len(evals["evals"]) >= 3
    assert all(case["prompt"] and case["expectations"] for case in evals["evals"])
    for reference in re.findall(r"`(references/[\w-]+\.md)`", text):
        assert (skill / reference).is_file(), reference
