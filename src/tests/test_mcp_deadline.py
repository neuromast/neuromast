"""A request's deadline is taken once, as the MCP server receives the call. Simulated only."""

from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from neuromast.mcp import tools
from neuromast.wiring import Local, Opened

from .gateway.rig import AGENT, Rig

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("delay_stage", ["validation", "scope"])
async def test_the_deadline_counts_validation_and_scope_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delay_stage: str
) -> None:
    now = [0]
    rigs: list[Rig] = []
    first_problem = tools.first_problem

    def slow_validation(validator: Draft202012Validator, instance: object) -> str | None:
        if validator is tools.BY_NAME["nm_request"].inputs:
            now[0] += 6000
        return first_problem(validator, instance)

    if delay_stage == "validation":
        monkeypatch.setattr(tools, "first_problem", slow_validation)

    def opener() -> Opened:
        rig = Rig(tmp_path)
        Rig.open.remove(rig)  # closed by the adapter, on the thread that opened it
        rig.gateway.executor.monotonic = lambda: now[0]
        scopes = rig.gateway.scopes

        def slow(principal: str) -> Any:
            now[0] += 6000  # the scope lookup waits behind other work for longer than expires_ms
            return scopes(principal)

        if delay_stage == "scope":
            rig.gateway.scopes = slow  # type: ignore[method-assign]
        rigs.append(rig)
        return rig.gateway, rig.close

    adapter = Local(opener, {}, monotonic=lambda: now[0])
    try:
        result = await tools.Tools(adapter, AGENT).call("nm_request", rigs[0].ask("c8", 400))
    finally:
        adapter.close()
    late: Any = result.structured_content
    assert rigs[0].cable.writes == 0
    assert (late["refused"]["reason"], late["refused"]["field"]) == ("expired", "expires_ms")
