"""The docs site adapter: its navigation covers the docs index and no staged link dangles."""

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest

SRC = Path(__file__).resolve().parents[1]
DOCS = SRC / "docs"
SITE = SRC / "site"
ZENSICAL = SITE / ".venv" / "bin" / "zensical"
FENCE = re.compile(r"^```.*?^```$", re.M | re.S)
LINK = re.compile(r"\]\(([^)\s]+)\)|^\[[^\]]+\]:\s+(\S+)|(?:src|srcset)=\"([^\"]+)\"", re.M)


def prepare(out: Path, repo: str | None = None) -> dict[str, Any]:
    """Run prepare.py, which uses the standard library only, and read what it staged."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCS_")}
    if repo:
        env["DOCS_REPO_URL"] = repo
    done = subprocess.run(
        [sys.executable, str(SITE / "prepare.py"), "--out", str(out)],
        cwd=SITE,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    staged: dict[str, Any] = json.loads((out / "staged.json").read_text())
    return staged


def indexed_pages() -> set[str]:
    """The docs pages src/docs/llms.txt lists, except the README outside src/docs."""
    text = (DOCS / "llms.txt").read_text()
    return {path for path in re.findall(r"^- \[[^\]]+\]\(([^)]+)\): ", text, re.M)} - {
        "../README.md"
    }


def nav_paths(node: object) -> list[str]:
    """Every page path in a Zensical nav tree, in order."""
    if isinstance(node, str):
        return [node]
    items: list[object] = []
    if isinstance(node, list):
        items = list(cast("list[object]", node))
    elif isinstance(node, dict):
        items = list(cast("dict[str, object]", node).values())
    return [path for item in items for path in nav_paths(item)]


def test_the_navigation_covers_every_indexed_page(tmp_path: Path) -> None:
    staged = prepare(tmp_path)
    assert sorted(staged["pages"]) == sorted(indexed_pages())
    config = tomllib.loads((tmp_path / "zensical.toml").read_text())["project"]
    pages = [path for path in nav_paths(config["nav"]) if not path.startswith("https://")]
    assert sorted(pages) == sorted(indexed_pages()) and len(pages) == len(set(pages))
    tabs = [next(iter(tab)) for tab in config["nav"]]
    assert tabs == [
        "Documentation",
        "Recipes",
        "Samples",
        "Showcases",
        "Reference",
        "Safety and status",
    ]


def test_every_staged_relative_link_resolves(tmp_path: Path) -> None:
    staged = prepare(tmp_path)
    assert staged["unresolved"] == []
    docs = tmp_path / "docs"
    generated = {"llms.txt"}
    for page in staged["pages"]:
        text = FENCE.sub("", (docs / page).read_text())
        for groups in LINK.findall(text):
            target = next(group for group in groups if group)
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            path = target.partition("#")[0]
            resolved = ((docs / page).parent / path).resolve()
            relative = resolved.relative_to(docs.resolve()).as_posix()
            assert resolved.exists() or relative in generated, (page, target)


def test_without_a_repository_url_the_site_links_to_no_repository(tmp_path: Path) -> None:
    staged = prepare(tmp_path)
    config = tomllib.loads((tmp_path / "zensical.toml").read_text())["project"]
    assert not {"repo_url", "repo_name", "edit_uri"} & set(config)
    assert staged["external"] and set(staged["external"].values()) == {""}
    for page in staged["pages"]:
        text = (tmp_path / "docs" / page).read_text()
        assert "-staging/" not in text and "\x01" not in text, page
    assert "Implementation README" not in (tmp_path / "zensical.toml").read_text()


def test_a_repository_url_sets_edit_and_source_links(tmp_path: Path) -> None:
    repo = "https://example.org/owner/project"
    staged = prepare(tmp_path, repo)
    config = tomllib.loads((tmp_path / "zensical.toml").read_text())["project"]
    assert (config["repo_url"], config["repo_name"]) == (repo, "project")
    assert config["edit_uri"] == "edit/main/src/docs/"
    assert all(url.startswith(f"{repo}/") for url in staged["external"].values())


def test_a_malformed_repository_url_is_refused(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCS_")}
    done = subprocess.run(
        [sys.executable, str(SITE / "prepare.py"), "--out", str(tmp_path)],
        cwd=SITE,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**env, "DOCS_REPO_URL": "javascript:alert(1)"},
    )
    assert done.returncode != 0 and "DOCS_REPO_URL" in done.stderr


@pytest.mark.parametrize(
    ("ref", "private"),
    [
        ("https://github.com/example/project-staging/blob/main/src/README.md", True),
        ("https://github.com/owner/repo/blob/main/src/notes/jetson.md", True),
        ("https://github.com/owner/repo/tree/main/research/private-notes", True),
        ("../../research/private-notes/draft.md", True),
        ("https://github.com/owner/repo/blob/main/src/docs/index.md", False),
        ("https://developer.apple.com/library/archive/documentation/x.html", False),
        ("../guides/run-conformance/", False),
    ],
)
def test_the_public_check_finds_staging_links(ref: str, private: bool) -> None:
    sys.path.insert(0, str(SITE))
    try:
        import verify_site  # pyright: ignore[reportMissingImports]
    finally:
        sys.path.remove(str(SITE))
    assert verify_site.private(ref) is private  # pyright: ignore[reportUnknownMemberType]


def test_the_source_pages_are_unchanged_by_staging(tmp_path: Path) -> None:
    before = {page: page.read_bytes() for page in DOCS.rglob("*.md")}
    prepare(tmp_path)
    assert {page: page.read_bytes() for page in DOCS.rglob("*.md")} == before


@pytest.mark.skipif(
    not ZENSICAL.is_file(), reason="site environment not installed: see CONTRIBUTING.md"
)
def test_the_site_builds_and_verifies(tmp_path: Path) -> None:
    prepare(tmp_path)
    build = subprocess.run(
        [str(ZENSICAL), "build", "-f", str(tmp_path / "zensical.toml"), "--clean"],
        cwd=SITE,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    verify = subprocess.run(
        [
            str(SITE / ".venv" / "bin" / "python"),
            str(SITE / "verify_site.py"),
            str(tmp_path / "site"),
        ],
        cwd=SITE,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert verify.returncode == 0, verify.stderr
