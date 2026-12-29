"""Stage src/docs as a Zensical project in .build/, without changing a source page.

The Markdown under src/docs stays the single source of truth and reads well on GitHub.
This adapter copies the pages named in NAV, rewrites links and figure paths for the
site's page URLs, adds presentation (status callouts, home cards) and writes
.build/zensical.toml. It uses the standard library only, so the docs tests can run it.

    uv run python prepare.py [--out DIR]

Environment: DOCS_SITE_URL (default http://127.0.0.1:8000/) sets the site URL.
DOCS_REPO_URL sets the repository that edit and source links point to, and DOCS_REPO_REF
(default main) the branch. DOCS_REPO_URL has no default: unset, the site links to no
repository, and a link to a source file outside the site keeps its text without a URL.
No public repository URL is written here; the owner chooses it at publication.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

SITE = Path(__file__).resolve().parent
SRC = SITE.parent
DOCS = SRC / "docs"
UNLINKED = "\x01unlinked\x01"
"""Marks a link whose target has no URL on this site; links() keeps only its text."""

Entry = str | tuple[str, str]
"""A page path relative to src/docs, or (label, path or URL)."""
IndexEntries = dict[str, tuple[str, str]]
"""src/docs/llms.txt as path -> (label, one-sentence summary)."""

# The checked navigation: header tab -> sidebar group -> pages. Every page in
# src/docs/llms.txt must appear here once; tests/test_docs_site.py checks it.
NAV: list[tuple[str, list[tuple[str, list[Entry]]]]] = [
    (
        "Documentation",
        [
            ("Get started", [("Introduction", "index.md"), "quickstart.md"]),
            (
                "Tutorials",
                [
                    ("Your first Pico", "tutorials/first-pico.md"),
                    ("Your first ESP32", "tutorials/first-esp32.md"),
                    ("Your first edge model", "tutorials/first-edge-model.md"),
                    ("Watch and wake", "tutorials/watch-and-wake.md"),
                ],
            ),
            (
                "Connect a client",
                [
                    "guides/connect-claude-code.md",
                    "guides/connect-codex.md",
                    ("Connect another MCP client", "guides/connect-any-mcp-client.md"),
                ],
            ),
            (
                "Devices and models",
                [
                    "guides/edge-fleet.md",
                    "guides/commission-a-site.md",
                    "guides/operate-a-site.md",
                    "guides/pi-zero-2w.md",
                    "guides/add-a-sensor-board.md",
                    "guides/write-a-board-profile.md",
                    "guides/run-a-board-session.md",
                    "guides/add-an-edge-model.md",
                    "guides/set-up-the-jetson-camera-worker.md",
                    "guides/add-an-instrument-adapter.md",
                ],
            ),
            (
                "Watches and routines",
                [
                    "guides/watch-a-plant.md",
                    "guides/arm-a-trigger.md",
                    "guides/approve-a-routine.md",
                    ("Set up the authority", "guides/set-up-the-authority.md"),
                ],
            ),
            (
                "Recovery and checks",
                [
                    "guides/recover-from-a-lost-link.md",
                    "guides/run-conformance.md",
                    "guides/run-the-onboarding-scorecard.md",
                ],
            ),
            (
                "Concepts",
                [
                    "concepts/how-neuromast-works.md",
                    "concepts/program-revisions.md",
                    "concepts/who-holds-what.md",
                    "concepts/facts-and-evidence.md",
                    "concepts/attention-and-wakes.md",
                    "concepts/simulated-scripted-real.md",
                ],
            ),
        ],
    ),
    (
        "Recipes",
        [
            (
                "Recipes",
                [("All recipes", "recipes/index.md"), "guides/write-a-recipe.md"],
            ),
            ("Set up", ["recipes/parts-to-paired-device.md"]),
            (
                "Sense and watch",
                ["recipes/soil-unplug.md", "recipes/room-sensors.md"],
            ),
            (
                "Safety drills",
                [
                    "recipes/press-the-stop.md",
                    "recipes/lose-the-agent.md",
                    "recipes/lose-a-reply.md",
                ],
            ),
            ("Tuning inside limits", ["recipes/tune-pulses-to-a-target.md"]),
        ],
    ),
    (
        "Samples",
        [("Samples", [("Sample catalog", "samples.md")])],
    ),
    (
        "Showcases",
        [
            ("Showcases", [("All showcases", "showcases/index.md")]),
            (
                "Plant bookcase",
                [
                    ("Plant bookcase", "showcases/plant-bookcase/index.md"),
                    ("Gateway and watch", "showcases/plant-bookcase/gateway-watch.md"),
                    ("Verify Pico pins", "showcases/plant-bookcase/photographed-pins.md"),
                    ("LED bench procedure", "showcases/plant-bookcase/dry-led-bench.md"),
                ],
            ),
        ],
    ),
    (
        "Reference",
        [
            ("Overview", [("Reference overview", "reference/index.md"), "reference/fleet.md"]),
            (
                "MCP tools",
                [
                    f"reference/tools/{name}.md"
                    for name in (
                        "nm_describe",
                        "nm_observe",
                        "nm_evidence",
                        "nm_objective",
                        "nm_request",
                        "nm_routine",
                        "nm_setup",
                        "nm_artifact",
                    )
                ],
            ),
            (
                "Device contract",
                [
                    f"reference/device/{name}.md"
                    for name in (
                        "hello",
                        "pair",
                        "describe",
                        "read",
                        "write",
                        "challenge",
                        "renew",
                        "stop",
                        "health",
                        "report",
                        "event",
                    )
                ],
            ),
            (
                "Look up",
                [
                    ("CLI", "reference/cli.md"),
                    "reference/refusals.md",
                    "reference/capabilities.md",
                    "glossary.md",
                    ("Implementation README", "../README.md"),
                ],
            ),
        ],
    ),
    (
        "Safety and status",
        [
            (
                "Operations",
                ["safety.md", "status.md", "troubleshooting.md"],
            ),
        ],
    ),
]

# Home page cards: index.md section heading -> (card title, icon, one line).
CARDS = {
    "Learn by doing": ("Learn", "graduation-cap", "Run the simulator and the samples."),
    "Do a task": ("Do", "wrench", "Set up a site, connect an agent and run a program."),
    "Look up an interface": ("Look up", "book-open", "Tools, device methods, refusals, CLI."),
    "Understand the system": ("Understand", "network", "Authority, evidence and attention."),
}
CARD_LINKS = 6

# Sections that do the same task on different platforms become content tabs:
# page -> (new heading, the existing headings that become tabs, in order).
TABS = {
    "guides/set-up-the-authority.md": (
        "Install the service",
        ["macOS with launchd", "Jetson with systemd"],
    ),
}

FENCED = re.compile(r"^(<!-- include[^\n]*-->\n)?```.*?^```[ \t]*$", re.M | re.S)
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"(\]\()([^)\s]+)(\))")
REF_DEF = re.compile(r"^(\[[^\]]+\]:[ \t]+)(\S+)", re.M)
PICTURE = re.compile(r"<picture>.*?</picture>", re.S)
ATTR = re.compile(r'\b(src|srcset)="([^"]+)"')
INDEX_ITEM = re.compile(r"^- \[([^\]]+)\]\(([^)]+)\): (.+)$", re.M)


@dataclass
class Staged:
    """What prepare() wrote, for verify_site.py and the tests."""

    out: Path
    pages: list[str] = field(default_factory=lambda: list[str]())
    figures: list[str] = field(default_factory=lambda: list[str]())
    external: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    unresolved: list[tuple[str, str]] = field(default_factory=lambda: list[tuple[str, str]]())


def nav_pages() -> list[str]:
    """Every docs page in the navigation, in order (external entries excluded)."""
    pages: list[str] = []
    for _, groups in NAV:
        for _, entries in groups:
            for entry in entries:
                path = entry if isinstance(entry, str) else entry[1]
                if (DOCS / path).resolve().is_relative_to(DOCS) and path.endswith(".md"):
                    pages.append(path)
    return pages


def index_entries() -> IndexEntries:
    """src/docs/llms.txt: path -> (label, one-sentence summary)."""
    text = (DOCS / "llms.txt").read_text()
    return {path: (label, summary) for label, path, summary in INDEX_ITEM.findall(text)}


def github_url(repo: str, ref: str, src_path: Path, fragment: str) -> str:
    """A GitHub URL for a path under src/; a folder gets a tree URL."""
    relative = src_path.relative_to(SRC.parent).as_posix()
    kind = "tree" if src_path.is_dir() else "blob"
    return f"{repo}/{kind}/{ref}/{relative}" + (f"#{fragment}" if fragment else "")


class Adapter:
    """Rewrites one page at a time for the site."""

    def __init__(self, staged: Staged, repo: str | None, ref: str) -> None:
        self.staged = staged
        self.repo = repo
        self.ref = ref
        self.pages = set(nav_pages())

    def target(self, page: str, target: str) -> str:
        """The site form of one link target written in a source page."""
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            return target
        path, _, fragment = target.partition("#")
        resolved = ((DOCS / page).parent / path).resolve()
        if not resolved.exists():
            self.staged.unresolved.append((page, target))
            return target
        if resolved.is_relative_to(DOCS):
            relative = resolved.relative_to(DOCS).as_posix()
            # Zensical rebases relative URLs (Markdown and raw HTML alike) from the
            # source file to the page URL, so staged targets keep their source form.
            if relative in self.pages or relative == "llms.txt":
                return target
            if relative.startswith("figures/") and relative.endswith(".svg"):
                self.staged.figures.append(relative)
                return target
        if not self.repo:
            self.staged.external[target] = ""
            return UNLINKED
        url = github_url(self.repo, self.ref, resolved, fragment)
        self.staged.external[target] = url
        return url

    def links(self, page: str, text: str) -> str:
        """Rewrite links outside code; leave fences and inline code byte-for-byte."""

        def prose(chunk: str) -> str:
            codes: list[str] = []

            def hold(match: re.Match[str]) -> str:
                codes.append(match.group(0))
                return f"\x00{len(codes) - 1}\x00"

            held = INLINE_CODE.sub(hold, chunk)
            held = LINK.sub(lambda m: m[1] + self.target(page, m[2]) + m[3], held)
            held = REF_DEF.sub(lambda m: m[1] + self.target(page, m[2]), held)
            held = PICTURE.sub(lambda m: self.picture(page, m[0]), held)
            held = re.sub(r"\[([^\]]*)\]\(" + UNLINKED + r"\)", r"\1", held)
            if UNLINKED in held:
                raise SystemExit(f"{page}: a source-file link needs DOCS_REPO_URL")
            return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m[1])], held)

        out: list[str] = []
        last = 0
        for match in FENCED.finditer(text):
            out.append(prose(text[last : match.start()]))
            out.append(match.group(0))
            last = match.end()
        out.append(prose(text[last:]))
        return "".join(out)

    def picture(self, page: str, html: str) -> str:
        """Record a figure's files and let the site palette, not only the OS, pick it."""
        html = ATTR.sub(lambda m: f'{m[1]}="{self.target(page, m[2])}"', html)
        html = html.replace(
            'media="(prefers-color-scheme: dark)"',
            'media="(prefers-color-scheme: dark)" data-nm-dark',
        )
        return f'<figure class="nm-figure" markdown="0">\n{html}\n</figure>'


def callouts(page: str, text: str) -> str:
    """Show the evidence status and the tutorial set-up as callouts."""
    kind = "warning" if page == "safety.md" else "info"

    def status(match: re.Match[str]) -> str:
        body = match[1].strip()
        return f'!!! {kind} "Status"\n\n    {body}\n'

    text = re.sub(r"^\*\*Status\.\*\* (.+)$", status, text, count=1, flags=re.M)
    if page.startswith("tutorials/"):
        text = re.sub(
            r"^(From a shell, open `src/`.+)$",
            lambda m: f'!!! tip "Before you start"\n\n    {m[1]}\n',
            text,
            count=1,
            flags=re.M,
        )
    return text


def tabs(page: str, text: str) -> str:
    """Fold sibling sections that do one task on different platforms into content tabs."""
    if page not in TABS:
        return text
    heading, names = TABS[page]
    sections = re.split(r"(?=^## )", text, flags=re.M)
    found = [i for i, part in enumerate(sections) if part[3:].split("\n", 1)[0] in names]
    if len(found) != len(names) or found != list(range(found[0], found[0] + len(names))):
        raise SystemExit(f"{page}: expected adjacent sections {names}")
    folded = [f"## {heading}\n\n"]
    for index in found:
        name, _, body = sections[index][3:].partition("\n")
        indented = "\n".join(f"    {line}" if line.strip() else "" for line in body.splitlines())
        folded.append(f'=== "{name}"\n\n{indented.strip(chr(10))}\n\n')
    return "".join(sections[: found[0]] + folded + sections[found[-1] + 1 :])


def home(text: str, adapter: Adapter) -> str:
    """Turn the home page's four link lists into cards; keep everything else."""
    sections = re.split(r"^## ", text, flags=re.M)
    head, rest = sections[0], sections[1:]
    cards: list[str] = []
    kept: list[str] = []
    for section in rest:
        heading, _, body = section.partition("\n")
        if heading not in CARDS:
            kept.append("## " + section)
            continue
        title, icon, line = CARDS[heading]
        links = re.findall(r"^- (\[[^\]]+\]\([^)]+\))$", body, re.M)
        shown = links[:CARD_LINKS]
        more = len(links) - len(shown)
        items = "\n".join(f"    - {link}" for link in shown)
        if more:
            noun = "guide" if more == 1 else "guides"
            items += f"\n\n    See the sidebar for {more} more {noun}."
        cards.append(
            f"-   :lucide-{icon}:{{ .lg .middle }} **{title}**\n\n"
            f"    ---\n\n    {line}\n\n{items}\n"
        )
    title, _, intro = head.partition("\n")
    # Lead sentence and status stay at the top; the figures follow the cards.
    figures = PICTURE.findall(intro)
    lead = intro
    captions: list[str] = []
    for picture in figures:
        # The caption is the paragraph that directly follows the figure, if any.
        rest = lead[lead.index(picture) + len(picture) :]
        after = re.match(r"\s*\n\n([^<\n][^\n]*(?:\n[^\n]+)*)", rest)
        caption = after[1].strip() if after else ""
        captions.append(caption)
        lead = lead.replace(picture, "", 1)
        if caption:
            lead = lead.replace(caption, "", 1)
    lead = re.sub(r"\n{3,}", "\n\n", lead)
    grid = '<div class="grid cards nm-cards" markdown>\n\n' + "\n".join(cards) + "\n</div>\n"
    shown_figures = "\n\n".join(
        f"{fig}\n\n{cap}" if cap else fig for fig, cap in zip(figures, captions, strict=True)
    )
    buttons = (
        "[Read your first fact](quickstart.md){ .md-button .md-button--primary } "
        "[See the safety model](safety.md){ .md-button }"
    )
    body = (
        f"{title}\n{lead.rstrip()}\n\n{buttons}\n\n{grid}\n## How it fits together\n\n"
        f"{shown_figures}\n\n" + "".join(kept)
    )
    return adapter.links("index.md", body)


def front_matter(page: str, summary: str, ref: str | None) -> str:
    """Front matter for the staged copy: description, and a source link for generated pages."""
    lines = ["---", f"description: {json.dumps(summary)}"]
    if page.startswith("reference/"):
        lines.append("generated: true")
        if ref:
            lines.append(f"source_ref: {json.dumps(ref)}")
    lines.append("---\n")
    return "\n".join(lines)


def toml_str(value: str) -> str:
    return json.dumps(value)


def nav_toml(entries: IndexEntries) -> str:
    """The nav array, with labels from the docs index unless NAV overrides them."""

    def item(entry: Entry, repo: str | None, ref: str) -> str | None:
        if isinstance(entry, str):
            label, path = entries[entry][0], entry
        else:
            label, path = entry
        if path.startswith("../"):
            if not repo:
                return None
            path = github_url(repo, ref, (DOCS / path).resolve(), "")
        return f"{{ {toml_str(label)} = {toml_str(path)} }}"

    repo, ref = _repo()
    tabs: list[str] = []
    for tab, groups in NAV:
        group_items: list[str] = []
        for group, items in groups:
            inner = ", ".join(i for i in (item(e, repo, ref) for e in items) if i)
            group_items.append(f"    {{ {toml_str(group)} = [{inner}] }}")
        tabs.append(f"  {{ {toml_str(tab)} = [\n" + ",\n".join(group_items) + "\n  ] }")
    return "nav = [\n" + ",\n".join(tabs) + "\n]\n"


def _repo() -> tuple[str | None, str]:
    """The repository for edit and source links, or None when DOCS_REPO_URL is unset."""
    repo = (os.environ.get("DOCS_REPO_URL") or "").strip().rstrip("/")
    if repo and not re.match(r"^https://[^/\s]+/[^/\s]+/[^/\s]+$", repo):
        raise SystemExit(f"DOCS_REPO_URL must be https://HOST/OWNER/REPO, not {repo!r}")
    return repo or None, os.environ.get("DOCS_REPO_REF") or "main"


def repo_toml(repo: str | None, ref: str) -> str:
    """The repository settings, or none at all, so the theme shows no source button."""
    if not repo:
        return ""
    return (
        f"repo_url = {toml_str(repo)}\n"
        f"repo_name = {toml_str(repo.rsplit('/', 1)[1])}\n"
        f"edit_uri = {toml_str(f'edit/{ref}/src/docs/')}\n"
    )


def llms_sections(entries: IndexEntries) -> str:
    """llmstxt sections from the navigation groups, with the tested summaries."""
    out: list[str] = []
    for _, groups in NAV:
        for group, items in groups:
            rows: list[str] = []
            for entry in items:
                path = entry if isinstance(entry, str) else entry[1]
                if path.startswith("../"):
                    continue
                rows.append(f"  {{ {toml_str(path)} = {toml_str(entries[path][1])} }}")
            if rows:
                out.append(f"{toml_str(group)} = [\n" + ",\n".join(rows) + ",\n]")
    return "\n".join(out)


def config(entries: IndexEntries, out: Path) -> str:
    site_url = os.environ.get("DOCS_SITE_URL") or "http://127.0.0.1:8000/"
    repo, ref = _repo()
    summary = re.search(r"^> (.+)$", (DOCS / "llms.txt").read_text(), re.M)
    assert summary
    template = (SITE / "zensical.template.toml").read_text()
    return (
        template.replace("@SITE_URL@", toml_str(site_url))
        .replace("@REPO@\n", repo_toml(repo, ref))
        .replace("@DESCRIPTION@", toml_str(summary[1]))
        .replace("@OVERRIDES@", toml_str(str(SITE / "overrides")))
        .replace("@NAV@", nav_toml(entries))
        .replace("@LLMS_SECTIONS@", llms_sections(entries))
    )


def prepare(out: Path) -> Staged:
    """Stage the docs and the config into out/, replacing whatever was there."""
    entries = index_entries()
    pages = nav_pages()
    missing = sorted(set(entries) - set(pages) - {"../README.md"})
    extra = sorted(set(pages) - set(entries))
    if missing or extra or len(pages) != len(set(pages)):
        raise SystemExit(f"navigation does not match llms.txt: missing {missing}, extra {extra}")
    docs = out / "docs"
    if docs.exists():
        shutil.rmtree(docs)
    docs.mkdir(parents=True)
    staged = Staged(out=out)
    repo, ref = _repo()
    adapter = Adapter(staged, repo, ref)
    for page in pages:
        source = (DOCS / page).read_text()
        text = callouts(page, source)
        text = home(text, adapter) if page == "index.md" else adapter.links(page, text)
        text = tabs(page, text)
        target = docs / page
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(front_matter(page, entries[page][1], ref if repo else None) + text)
        staged.pages.append(page)
    figures = DOCS / "figures"
    for svg in sorted(figures.glob("*.svg")):
        (docs / "figures").mkdir(exist_ok=True)
        shutil.copy2(svg, docs / "figures" / svg.name)
    if (figures / "figures.json").exists():
        shutil.copy2(figures / "figures.json", docs / "figures" / "figures.json")
    shutil.copytree(SITE / "assets", docs / "assets", dirs_exist_ok=True)
    (out / "zensical.toml").write_text(config(entries, out))
    (out / "staged.json").write_text(
        json.dumps(
            {
                "pages": staged.pages,
                "figures": sorted(set(staged.figures)),
                "external": staged.external,
                "unresolved": staged.unresolved,
            },
            indent=2,
        )
        + "\n"
    )
    return staged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage src/docs as a Zensical project.")
    parser.add_argument("--out", type=Path, default=SITE / ".build")
    args = parser.parse_args(argv)
    staged = prepare(args.out.resolve())
    for page, target in staged.unresolved:
        print(f"unresolved link in {page}: {target}", file=sys.stderr)
    print(
        f"staged {len(staged.pages)} pages, {len(set(staged.figures))} figures in use, "
        f"{sum(1 for url in staged.external.values() if url)} links to the repository, "
        f"{sum(1 for url in staged.external.values() if not url)} kept as text "
        f"(no DOCS_REPO_URL), into {args.out}"
    )
    return 1 if staged.unresolved else 0


if __name__ == "__main__":
    raise SystemExit(main())
