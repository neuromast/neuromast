"""Check a built docs site: every page, link, fragment, figure and agent export.

    uv run python verify_site.py [SITE_DIR] [--public]

SITE_DIR defaults to .build/site; the staged page list comes from .build/staged.json.
--public also fails on links into the staging repository or its private folders, for a
build the owner means to publish. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

SITE = Path(__file__).resolve().parent
PRIVATE = ("/src/notes/", "/research/", "/archive/", "/design/context/")
"""Staging-only folders. A public build may not link to them on this site or on GitHub."""


def private(ref: str) -> bool:
    """Whether a link reaches the staging repository or a staging-only folder."""
    parts = urlsplit(ref)
    repo_path = parts.path.strip("/").split("/")
    if parts.netloc == "github.com" and len(repo_path) >= 2 and repo_path[1].endswith("-staging"):
        return True
    if parts.netloc not in ("", "github.com"):
        return False
    path = "/" + parts.path.lstrip("./")
    return any(marker in path for marker in PRIVATE)


class Page(HTMLParser):
    """Collect one page's ids, links, sources and figure markers."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.refs: list[str] = []
        self.dark_sources: list[str] = []
        self.admonitions: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if "id" in values:
            self.ids.add(values["id"])
        if tag == "a" and "name" in values:
            self.ids.add(values["name"])
        for name in ("href", "src"):
            if name in values and tag != "link":
                self.refs.append(values[name])
        if tag == "link" and values.get("rel") in ("stylesheet", "alternate", "describedby"):
            self.refs.append(values.get("href", ""))
        if tag == "source" and "srcset" in values:
            self.refs.append(values["srcset"])
            if "data-nm-dark" in values:
                self.dark_sources.append(values["srcset"])
        if tag == "div" and "admonition" in values.get("class", "").split():
            self.admonitions.append(values["class"])


def page_url(page: str) -> str:
    parts = Path(page).with_suffix("").parts
    if parts[-1] == "index":
        parts = parts[:-1]
    return "/".join(parts) + "/" if parts else ""


def resolve(site: Path, base: str, ref: str) -> tuple[Path, str] | None:
    """The file a local reference points at and its fragment, or None if external."""
    parts = urlsplit(ref)
    if parts.scheme or parts.netloc or ref.startswith(("mailto:", "javascript:", "data:")):
        return None
    if not parts.path:
        return site / base / "index.html", parts.fragment
    target = (site / base / unquote(parts.path)).resolve()
    if target.is_dir():
        target = target / "index.html"
    return target, parts.fragment


def verify(site: Path, public: bool = False) -> list[str]:
    """Every problem found in the built site, as a list of messages."""
    problems: list[str] = []
    staged = json.loads((site.parent / "staged.json").read_text())
    pages: list[str] = staged["pages"]
    parsed: dict[Path, Page] = {}

    def parse(path: Path) -> Page:
        if path not in parsed:
            parser = Page()
            parser.feed(path.read_text())
            parsed[path] = parser
        return parsed[path]

    for name in ("llms.txt", "llms-full.txt", "search.json", "sitemap.xml", "404.html"):
        if not (site / name).is_file():
            problems.append(f"missing {name}")
    llms = (site / "llms.txt").read_text() if (site / "llms.txt").is_file() else ""

    for page in pages:
        base = page_url(page)
        html = site / base / "index.html"
        markdown = site / base / "index.md"
        if not html.is_file():
            problems.append(f"{page}: no {base}index.html")
            continue
        if not markdown.is_file():
            problems.append(f"{page}: no Markdown export {base}index.md")
        if f"{base}index.md" not in llms:
            problems.append(f"{page}: not listed in llms.txt")
        parser = parse(html)
        source = (SITE.parent / "docs" / page).read_text()
        if "**Status.**" in source and not parser.admonitions:
            problems.append(f"{page}: its status label is not shown as a callout")
        if source.count("<picture>") != len(parser.dark_sources):
            problems.append(
                f"{page}: {source.count('<picture>')} pictures in the source, "
                f"{len(parser.dark_sources)} palette-aware in the site"
            )
        for ref in parser.refs:
            if public and private(ref):
                problems.append(f"{page}: link to a private location {ref}")
            found = resolve(site, base, ref)
            if found is None:
                continue
            target, fragment = found
            if not target.is_file():
                problems.append(f"{page}: broken link {ref}")
                continue
            if fragment and target.suffix == ".html" and fragment not in parse(target).ids:
                problems.append(f"{page}: missing anchor {ref}")

    for figure in staged["figures"]:
        if not (site / figure).is_file():
            problems.append(f"missing figure {figure}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a built docs site.")
    parser.add_argument("site", type=Path, nargs="?", default=SITE / ".build" / "site")
    parser.add_argument("--public", action="store_true")
    args = parser.parse_args(argv)
    site = args.site.resolve()
    problems = verify(site, args.public)
    for problem in problems:
        print(problem, file=sys.stderr)
    pages = len(json.loads((site.parent / "staged.json").read_text())["pages"])
    status = "failed" if problems else "passed"
    print(f"verify_site {status}: {pages} pages, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
