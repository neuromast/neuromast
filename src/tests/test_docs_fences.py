"""The include check counts every fenced code block: indented, tilde and longer fences too."""

from pathlib import Path

import pytest

from .test_docs import test_every_code_block_is_included_from_disk as check

HEAD = "# T\n\nOne sentence.\n\n"
INCLUDED = "<!-- include: docs/_snippets/approve_routine.txt -->\n```text\n{code}```\n"


def page(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "page.md"
    path.write_text(HEAD + text)
    return path


def included() -> str:
    code = (
        Path(__file__).resolve().parents[1] / "docs" / "_snippets" / "approve_routine.txt"
    ).read_text()
    return INCLUDED.format(code=code)


def test_an_included_block_passes(tmp_path: Path) -> None:
    check(page(tmp_path, included()))


@pytest.mark.parametrize(
    "typed",
    [
        "1. Run this:\n\n   ```sh\n   uv run neuromast serve --sim --typo\n   ```\n",
        "~~~sh\nuv run neuromast typed\n~~~\n",
        "\t```sh\n\tuv run neuromast typed\n\t```\n",
        "````markdown\n```sh\nuv run neuromast typed\n```\n````\n",
    ],
    ids=["indented", "tilde", "tab-indented", "longer-fence"],
)
def test_a_typed_block_is_refused(tmp_path: Path, typed: str) -> None:
    with pytest.raises(AssertionError, match="a code block has no include line"):
        check(page(tmp_path, included() + "\n" + typed))
