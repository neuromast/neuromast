"""The skills never call a tool or action "not built" that the server's catalogue serves."""

import re
from pathlib import Path
from typing import Any, cast

from neuromast.mcp.catalogue import TOOLS

SRC = Path(__file__).resolve().parents[1]

NOT_BUILT = re.compile(r"not built|isn't built|is not implemented|not implemented", re.IGNORECASE)


def _actions(node: Any, found: set[str]) -> set[str]:
    if isinstance(node, dict):
        for key, value in cast(dict[str, Any], node).items():
            if key == "action" and isinstance(value, dict):
                spec = cast(dict[str, Any], value)
                found.update(spec.get("enum", []))
                if "const" in spec:
                    found.add(spec["const"])
            _actions(value, found)
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            _actions(item, found)
    return found


def served() -> set[str]:
    """Every tool name and every `action` value the catalogue's input schemas accept."""
    names: set[str] = set()
    for tool in TOOLS:
        names.add(tool.name)
        _actions(tool.input_schema, names)
    return names


def not_built_claims(text: str) -> set[str]:
    """Code names in any sentence or bullet that calls something not built."""
    claims: set[str] = set()
    for line in text.splitlines():
        # A bullet's bold tool name governs the whole bullet, so test sentence by sentence
        # but include the bullet's lead name.
        lead = re.match(r"\s*- \*\*`([\w.]+)`\*\*", line)
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if NOT_BUILT.search(sentence):
                claims.update(re.findall(r"`([\w.]+)`", sentence))
                if lead:
                    claims.add(lead.group(1))
    return claims


def test_the_check_finds_a_not_built_claim() -> None:
    text = "- **`nm_artifact`** (`build`). Not built in this build.\n`run_routine` is not built."
    assert not_built_claims(text) == {"nm_artifact", "run_routine"}


def test_the_catalogue_serves_the_artifact_and_routine_paths() -> None:
    assert {"nm_artifact", "stage", "evaluate", "install", "run_routine"} <= served()


def test_no_skill_calls_a_served_tool_or_action_not_built() -> None:
    names = served()
    wrong = {
        str(page.relative_to(SRC)): sorted(not_built_claims(page.read_text()) & names)
        for page in sorted((SRC / "skills").rglob("*.md"))
    }
    assert {page: found for page, found in wrong.items() if found} == {}
