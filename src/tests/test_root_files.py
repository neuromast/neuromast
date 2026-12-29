"""The repository root: README, community files, licence and CI, checked against the package.

These tests read files beside `src/`, so they skip when `src/` stands alone, as in a bare archive.
"""

import hashlib
import re
import tomllib
from pathlib import Path
from typing import TypeAlias

import pytest

SRC = Path(__file__).resolve().parents[1]
ROOT = SRC.parent
IN_REPOSITORY = all((ROOT / name).exists() for name in ("README.md", "design", ".github"))
pytestmark = pytest.mark.skipif(
    not IN_REPOSITORY, reason="src/ stands alone: no repository root beside it"
)

README = ROOT / "README.md"
COMMUNITY = ("SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md")
GITHUB = ROOT / ".github"
WORKFLOW = GITHUB / "workflows" / "check.yml"
STORY = SRC / "examples" / "stories" / "first-reading"


def pages() -> list[Path]:
    """The root README, the community files and the Markdown under `.github/`."""
    if not IN_REPOSITORY:
        return []
    return [README, *(ROOT / name for name in COMMUNITY), *sorted(GITHUB.rglob("*.md"))]


def yaml_files() -> list[Path]:
    return sorted(GITHUB.rglob("*.yml")) if IN_REPOSITORY else []


def page_id(path: Path) -> str:
    return str(path.relative_to(ROOT))


STAGING_ONLY = ("research/", "archive/", "design/context")
"""Folders that stay in staging: nothing at the root may point into them."""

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
    "conforms to",
    "is compliant",
    "certified",
)
"""The docs tests' list in `tests/test_docs.py`, plus conformance claims."""
LATIN = re.compile(r"\b(e\.g\.|i\.e\.|etc\.)")
CODE = re.compile(r"^```.*?^```$|`[^`\n]*`", re.M | re.S)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
BLOCK = re.compile(r"^```([\w-]*)\n(.*?)^```$", re.M | re.S)
INCLUDE = re.compile(r"<!-- include: (\S+) -->\n```[\w-]*\n(.*?)^```$", re.M | re.S)
APACHE_2_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
"""SHA-256 of https://www.apache.org/licenses/LICENSE-2.0.txt, byte for byte."""
PINNED = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")


def prose(text: str) -> str:
    """The text without code blocks, inline code or HTML comments."""
    return re.sub(r"<!--.*?-->", "", CODE.sub("", text), flags=re.S)


# A strict reader for the block-style YAML subset the files in .github/ use. It refuses anything
# outside that subset, so a file it accepts is valid YAML with the meaning shown here.

Yaml: TypeAlias = "str | int | bool | list[Yaml] | dict[str, Yaml] | None"


class YamlSubsetError(ValueError):
    """The text uses YAML this reader does not accept."""


def _strip_comment(text: str) -> str:
    quote = ""
    for index, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'" and (index == 0 or text[index - 1] in " [,"):
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] == " "):
            return text[:index].rstrip()
    if quote:
        raise YamlSubsetError(f"unterminated quote in {text!r}")
    return text.rstrip()


def _scalar(text: str) -> Yaml:
    text = _strip_comment(text).strip()
    if text[:1] in ("{", "&", "*", "!", "|", ">", "%", "@", "`"):
        raise YamlSubsetError(f"unsupported scalar {text!r}")
    if text.startswith("["):
        if not text.endswith("]") or "[" in text[1:]:
            raise YamlSubsetError(f"unsupported flow sequence {text!r}")
        inner = text[1:-1].strip()
        return [_scalar(item) for item in inner.split(",")] if inner else []
    if text[:1] in "\"'":
        if len(text) < 2 or text[-1] != text[0] or text[0] in text[1:-1]:
            raise YamlSubsetError(f"unsupported quoted scalar {text!r}")
        return text[1:-1]
    if ": " in text or text.endswith(":"):
        raise YamlSubsetError(f"a plain scalar holds a mapping indicator: {text!r}")
    if text in ("", "~", "null"):
        return None
    if text in ("true", "false"):
        return text == "true"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


class _Reader:
    def __init__(self, text: str) -> None:
        if "\t" in text:
            raise YamlSubsetError("tab character")
        self.lines = text.splitlines()
        self.index = 0

    def skip(self) -> None:
        while self.index < len(self.lines):
            stripped = self.lines[self.index].strip()
            if stripped and not stripped.startswith("#"):
                return
            self.index += 1

    def indent(self) -> int:
        self.skip()
        if self.index >= len(self.lines):
            return -1
        line = self.lines[self.index]
        return len(line) - len(line.lstrip(" "))

    def block(self, indent: int) -> Yaml:
        line = self.lines[self.index][indent:]
        return self.sequence(indent) if line.startswith("-") else self.mapping(indent)

    def sequence(self, indent: int) -> Yaml:
        items: list[Yaml] = []
        while self.indent() == indent and self.lines[self.index][indent:].startswith("-"):
            line = self.lines[self.index]
            rest = line[indent + 1 :]
            if rest and not rest.startswith(" "):
                raise YamlSubsetError(f"line {self.index + 1}: no space after '-'")
            body = rest.strip()
            if not body or body.startswith("#"):
                self.index += 1
                child = self.indent()
                if child <= indent:
                    raise YamlSubsetError(f"line {self.index}: empty sequence item")
                items.append(self.block(child))
            elif re.match(r"[\w.-]+:( |$)", body):
                inner = indent + 1 + len(rest) - len(rest.lstrip(" "))
                self.lines[self.index] = " " * inner + body
                items.append(self.mapping(inner))
            else:
                items.append(_scalar(body))
                self.index += 1
        return items

    def mapping(self, indent: int) -> Yaml:
        result: dict[str, Yaml] = {}
        while self.indent() == indent:
            line = self.lines[self.index][indent:]
            found = re.match(r"([\w.-]+):(?: (.*))?$", line)
            if found is None:
                raise YamlSubsetError(f"line {self.index + 1}: not a mapping entry: {line!r}")
            key, value = found.group(1), _strip_comment(found.group(2) or "")
            if key in result:
                raise YamlSubsetError(f"line {self.index + 1}: duplicate key {key!r}")
            self.index += 1
            if value == "|":
                result[key] = self.literal(indent)
            elif value:
                result[key] = _scalar(value)
            else:
                child = self.indent()
                result[key] = self.block(child) if child > indent else None
        if self.indent() > indent:
            raise YamlSubsetError(f"line {self.index + 1}: unexpected indentation")
        return result

    def literal(self, indent: int) -> str:
        body: list[str] = []
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.strip() and len(line) - len(line.lstrip(" ")) <= indent:
                break
            body.append(line)
            self.index += 1
        while body and not body[-1].strip():
            body.pop()
        if not body:
            raise YamlSubsetError(f"line {self.index}: empty block scalar")
        margin = min(len(line) - len(line.lstrip(" ")) for line in body if line.strip())
        return "\n".join(line[margin:] for line in body) + "\n"


def load_yaml(text: str) -> Yaml:
    """Parse the block-style YAML subset; raise `YamlSubsetError` on anything else."""
    reader = _Reader(text)
    start = reader.indent()
    if start != 0:
        raise YamlSubsetError("the document must start at column 0")
    value = reader.block(0)
    if reader.indent() != -1:
        raise YamlSubsetError(f"line {reader.index + 1}: text after the document")
    return value


def mapping(value: Yaml) -> dict[str, Yaml]:
    assert isinstance(value, dict), value
    return value


def sequence(value: Yaml) -> list[Yaml]:
    assert isinstance(value, list), value
    return value


def test_the_yaml_reader_reads_its_subset_and_refuses_the_rest() -> None:
    text = 'a: 1\nb:\n  - x # note\n  - k: "v"\n    n: [3.11, "3.13"]\nc: |\n  one\n\n  two\n'
    assert load_yaml(text) == {
        "a": 1,
        "b": ["x", {"k": "v", "n": ["3.11", "3.13"]}],
        "c": "one\n\ntwo\n",
    }
    for bad in ("a: {b: 1}\n", "a: 1\na: 2\n", "a: &x 1\n", "a:\n\tb: 1\n", "  a: 1\n"):
        with pytest.raises(YamlSubsetError):
            load_yaml(bad)


@pytest.mark.parametrize("page", pages(), ids=page_id)
def test_every_relative_link_resolves_and_stays_public(page: Path) -> None:
    for target in LINK.findall(prose(page.read_text())):
        if target.startswith(("https://", "#")):
            continue
        assert not target.startswith(("http://", "mailto:")), f"{target}: use https, no email"
        resolved = (page.parent / target.partition("#")[0]).resolve()
        assert resolved.exists(), target
        assert resolved.is_relative_to(ROOT), target


@pytest.mark.parametrize("page", [*pages(), *yaml_files()], ids=page_id)
def test_nothing_points_into_a_staging_only_folder(page: Path) -> None:
    text = page.read_text()
    assert [folder for folder in STAGING_ONLY if folder in text] == []


@pytest.mark.parametrize("page", pages(), ids=page_id)
def test_no_banned_phrase_or_latin_abbreviation(page: Path) -> None:
    text = prose(page.read_text()).lower()
    assert [phrase for phrase in BANNED if phrase in text] == []
    assert LATIN.findall(text) == []


@pytest.mark.parametrize("page", [README, *(ROOT / name for name in COMMUNITY)], ids=page_id)
def test_a_page_opens_with_its_title_and_one_sentence(page: Path) -> None:
    lines = page.read_text().splitlines()
    assert lines[0].startswith("# ") and lines[1] == ""
    summary = lines[2]
    assert summary.endswith(".") and not re.search(r"\.\s+[A-Z`]", summary), summary


def test_the_readme_leads_to_the_current_interfaces_and_hardware_status() -> None:
    text = README.read_text()
    for path in ("src/docs/status.md", "src/docs/llms.txt", "src/docs/reference/index.md"):
        assert f"({path})" in text
    assert "simulated plant" in text
    assert "read-only sensor driver from RAM" in text


def test_the_readme_quickstart_is_the_tested_first_reading_story() -> None:
    text = README.read_text()
    manifest = tomllib.loads((SRC / "examples" / "manifest.toml").read_text())
    story = next(s for s in manifest["story"] if s["name"] == STORY.name)
    assert story["label"] == "simulated" and story["output"] == "output.txt"
    run = re.search(r"\*\*Run\*\* from `src/`: `([^`]+)`", (STORY / "README.md").read_text())
    assert run is not None
    shells = [code for language, code in BLOCK.findall(text) if language == "sh"]
    assert len(shells) == 1, "the README has one copy-and-run block"
    commands = shells[0].splitlines()
    assert commands[0].startswith("git clone https://")
    assert re.fullmatch(r"cd \S+/src", commands[1]) and commands[2] == "uv sync --locked"
    assert commands[3:] == [run.group(1)]
    included = INCLUDE.findall(text)
    assert included == [
        (f"src/{STORY.relative_to(SRC)}/output.txt", (STORY / "output.txt").read_text())
    ]
    assert text.index(shells[0]) < text.index(included[0][1])


def test_every_github_yaml_file_parses() -> None:
    files = yaml_files()
    assert WORKFLOW in files
    for path in files:
        assert isinstance(load_yaml(path.read_text()), dict), path


def test_the_workflow_runs_the_one_gate_with_least_privilege_and_pinned_actions() -> None:
    workflow = mapping(load_yaml(WORKFLOW.read_text()))
    triggers = mapping(workflow["on"])
    assert set(triggers) == {"push", "pull_request"}
    assert all(value is None for value in triggers.values()), "every branch"
    assert workflow["permissions"] == {"contents": "read"}
    assert mapping(workflow["concurrency"])["cancel-in-progress"] is True
    jobs = mapping(workflow["jobs"])
    requires = tomllib.loads((SRC / "pyproject.toml").read_text())["project"]["requires-python"]
    gate = mapping(jobs["gate"])
    matrix = mapping(mapping(gate["strategy"])["matrix"])
    assert {"ubuntu-latest", "macos-latest"} <= set(sequence(matrix["os"]))
    pythons = sequence(matrix["python"])
    assert requires == f">={pythons[0]}" and {"3.11", "3.12", "3.13"} <= set(pythons)
    for name, job in jobs.items():
        steps = [mapping(step) for step in sequence(mapping(job)["steps"])]
        runs = [str(step.get("run", "")) for step in steps]
        assert "src/scripts/bootstrap" in runs and "src/scripts/check" in runs, name
        assert runs.index("src/scripts/bootstrap") < runs.index("src/scripts/check"), name
        for step in steps:
            if "uses" in step:
                assert PINNED.match(str(step["uses"])), step["uses"]
    micropython = mapping(jobs["micropython"])
    assert "continue-on-error" not in micropython
    extra_checks = {"src/scripts/check-wheel", "src/scripts/check-usb"}
    assert extra_checks <= {
        str(mapping(step).get("run")) for step in sequence(micropython["steps"])
    }
    for check in extra_checks:
        assert (SRC.parent / check).stat().st_mode & 0o111
    assert "v1.29" in WORKFLOW.read_text()


def test_dependabot_watches_the_actions_and_the_lockfiles() -> None:
    config = mapping(load_yaml((GITHUB / "dependabot.yml").read_text()))
    updates = [mapping(update) for update in sequence(config["updates"])]
    assert {(u["package-ecosystem"], u["directory"]) for u in updates} == {
        ("github-actions", "/"),
        ("uv", "/src"),
        ("uv", "/src/site"),
    }
    # The docs site has its own lockfile (docs.yml installs from it): watch it like src/.
    assert (SRC / "site" / "uv.lock").is_file()
    uv = {str(u["directory"]): u for u in updates if u["package-ecosystem"] == "uv"}
    assert uv["/src/site"]["schedule"] == uv["/src"]["schedule"]
    assert uv["/src/site"]["groups"] == uv["/src"]["groups"]


def test_the_licence_is_the_one_the_package_declares() -> None:
    project = tomllib.loads((SRC / "pyproject.toml").read_text())["project"]
    assert project["license"] == "Apache-2.0"
    text = (ROOT / "LICENSE").read_bytes()
    assert hashlib.sha256(text).hexdigest() == APACHE_2_SHA256
    assert "[Apache-2.0](LICENSE)" in README.read_text()
