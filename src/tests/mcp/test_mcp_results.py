"""Each refusal reads as one sentence an agent can act on: who, why, what was sent, what next."""

from typing import Any

import pytest
from fake_gateway import record

from neuromast.contract.messages import REASONS, RETRIES
from neuromast.mcp.catalogue import TOOLS
from neuromast.mcp.results import explain, tool_result

CASES: list[tuple[dict[str, Any], str]] = [
    (
        record("request-refused")["refused"],
        "Refused by device: a value is outside its limit. You sent for_ms = 900 ms. "
        "The bound is 500 ms. Next: never resend this value; send a new cmd within the bound.",
    ),
    (
        record("request-window-ended")["refused"],
        "Refused by authority: your grant does not allow this. You sent armed.until = "
        "2026-11-22T19:15:04Z. The bound is 2026-11-22T19:15:00Z. Next: read nm_describe "
        "what=grant for what you may do; ask the owner; only the console can change this.",
    ),
    (
        {"reason": "stale_revision", "field": "expect_rev", "value": 1, "bound": 2},
        "Refused by gateway: the thing changed since you read it. You sent expect_rev = 1. "
        "The bound is 2. Next: read nm_describe what=thing for its boot and rev, "
        "then retry with a new cmd.",
    ),
    (
        {"reason": "stop_latched", "field": "scope", "retry": "after_local_reset"},
        "Refused by gateway: a stop is latched on this domain. "
        "Next: a person must reset it at the device first.",
    ),
    (
        {"reason": "unsupported", "field": "cmd", "retry": "never"},
        "Refused by gateway: no request or dry run with this cmd is recorded. Next: check that "
        "the cmd is the one you sent; a call refused for its scope is not recorded.",
    ),
    (
        {"reason": "busy", "retry": "later", "retry_after_ms": 2000},
        "Refused by gateway: the thing is busy. Next: retry after 2000 ms.",
    ),
    (
        {"reason": "interlock", "field": "door", "native": {"code": "E12", "text": "OPEN"}},
        "Refused by gateway: an interlock holds the output off. The field is door. "
        "Native code E12; its text is data. Next: do not send this request again unchanged.",
    ),
    (
        {"reason": "bad_unit", "field": "level", "unit": "mV", "retry": "never"},
        "Refused by gateway: a value has the wrong unit. The field is level. "
        "Next: send level in mV.",
    ),
    (
        {"reason": "over_budget", "field": "on_ms_per_day", "value": 10400, "bound": 10000},
        "Refused by gateway: the budget is spent. You sent on_ms_per_day = 10400. "
        "The bound is 10000. Next: ask for less or wait for the budget to refill; "
        "nm_describe shows what is left.",
    ),
    (
        {"reason": "command_conflict", "field": "cmd", "retry": "never"},
        "Refused by gateway: this cmd was already used for a different request. "
        "The field is cmd. Next: use a new cmd.",
    ),
    (
        {"reason": "fault", "field": "reply", "retry": "later", "retry_after_ms": 1000}
        | {"dry": True},
        "Refused by gateway: the node's reply to this dry run was lost. Next: a dry run never "
        "acts, so nothing moved; run the dry run again after 1000 ms.",
    ),
    (
        {"reason": "fenced", "retry": "after_reconcile"},
        "Refused by gateway: an earlier command on this output has no known outcome yet. Next: "
        "read the earlier command with nm_observe mode=command; the fence lifts once its outcome "
        "is known, and a stop still passes.",
    ),
]


@pytest.mark.parametrize(("refusal", "sentence"), CASES)
def test_a_refusal_names_the_enforcer_field_value_bound_and_next_step(
    refusal: dict[str, Any], sentence: str
) -> None:
    assert explain({"enforcer": "gateway", "retry": "never", **refusal}) == sentence


@pytest.mark.parametrize("reason", REASONS)
@pytest.mark.parametrize("retry", RETRIES)
def test_every_reason_and_retry_has_words(reason: str, retry: str) -> None:
    refusal = {"reason": reason, "enforcer": "device", "retry": retry, "retry_after_ms": 10}
    assert explain(refusal).startswith("Refused by device: ")


def test_a_shared_account_refusal_names_the_authority_and_how_to_give_it_its_own() -> None:
    shared = {"reason": "denied", "field": "authority", "enforcer": "authority"}
    sentence = explain(shared | {"retry": "after_owner"})
    assert sentence == (
        "Refused by authority: it runs under the server's own account, so it refuses every "
        "agent pulse. Next: the owner runs the authority service under its own account, as "
        "neuromast/gateway/README.md shows, and serves with --gateway; dry runs and stops "
        "still reach the node."
    )
    assert "ask the owner" not in sentence and "grant" not in sentence


def test_a_scope_refusal_names_serving_with_act_only_when_that_would_lift_it() -> None:
    scope = {"reason": "denied", "field": "scope", "value": ["act"], "bound": ["observe"]}
    scope |= {"enforcer": "gateway", "retry": "after_owner"}
    general = "this needs scope act; your grant holds observe. Ask the owner; "
    assert explain(scope).endswith(general + "only the console can change this.")
    assert explain(scope, serve_act=True).endswith(
        "this needs scope act; your grant holds observe. This server runs the simulator: "
        "serve with --act for the act grant."
    )
    result = tool_result({"refused": scope}, serve_act=True)
    assert "serve with --act" in getattr(result.content[1], "text", "")


def test_a_refused_result_is_an_error_whose_first_block_is_the_json() -> None:
    result = tool_result(record("request-refused"))
    assert result.is_error and result.structured_content == record("request-refused")
    assert len(result.content) == 2


def test_no_tool_offers_an_approval_action() -> None:
    for spec in TOOLS:
        actions = spec.input_schema.get("properties", {}).get("action", {}).get("enum", [])
        assert not [action for action in actions if action.startswith("approv")]
