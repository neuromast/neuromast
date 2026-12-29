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
        "Refused by gateway: this lookup found no receipt for the cmd. Next: if this was a "
        "stop, use the local stop immediately. Check the original cmd and gateway. An early "
        "scope check can reject a request before logging. A stop refusal can have a receipt. "
        "Do not resend an uncertain request.",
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


def test_a_gateway_omitting_the_required_scope_cannot_establish_the_current_grant() -> None:
    said = explain({"reason": "denied", "field": "scope", "enforcer": "gateway", "retry": "never"})
    assert "check the target" in said and "holds no scope" not in said


def test_a_blind_watch_names_the_model_and_the_read_to_make_after_waiting() -> None:
    data: dict[str, Any] = {
        "reason": "prereq",
        "field": "health",
        "enforcer": "gateway",
        "retry": "later",
        "retry_after_ms": 1000,
    }
    said = explain(data, action="arm")
    assert "model failure" in said and "1000 ms" in said and "nm_observe mode=snapshot" in said
    assert "observe permission" in said and "owner" in said


def test_a_tuning_bound_does_not_recommend_an_output_request() -> None:
    said = explain(
        {
            "reason": "out_of_range",
            "field": "hold_ms",
            "value": 900,
            "bound": {"min": 1000, "max": 10000},
            "enforcer": "gateway",
            "retry": "never",
        },
        action="retune",
    )
    assert "nm_routine action=status" in said and "cmd" not in said
    assert "900" in said and "1000" in said


def test_a_refused_result_is_an_error_whose_first_block_is_the_json() -> None:
    result = tool_result(record("request-refused"))
    assert result.is_error and result.structured_content == record("request-refused")
    assert len(result.content) == 2


def test_incomplete_command_history_does_not_prove_the_action_never_happened() -> None:
    result = tool_result(
        {
            "mode": "command",
            "journal_rev": 42,
            "gap": True,
            "command": {
                "cmd": "older",
                "receipt": "rcpt:none",
                "journal_rev": 42,
                "state": "unknown",
            },
        }
    )
    assert not result.is_error and result.structured_content
    assert result.structured_content["command"]["state"] == "unknown"
    guidance = getattr(result.content[1], "text", "")
    assert "Do not send cmd older again" in guidance
    assert "retained history" in guidance and "owner" in guidance


def test_no_tool_offers_an_approval_action() -> None:
    for spec in TOOLS:
        actions = spec.input_schema.get("properties", {}).get("action", {}).get("enum", [])
        assert not [action for action in actions if action.startswith("approv")]


@pytest.mark.parametrize(
    ("reason", "retry"),
    [
        ("expired", "new_admission"),
        ("expired", "never"),
        ("command_conflict", "never"),
        ("stale_revision", "new_admission"),
        ("out_of_range", "never"),
    ],
)
def test_renewal_requires_the_existing_live_hold_identifier(reason: str, retry: str) -> None:
    said = explain(
        {"reason": reason, "retry": retry, "enforcer": "device", "field": "cmd"},
        action="renew",
    )
    assert "new cmd" not in said
    assert "original cmd" in said and "nm_observe mode=command" in said
    assert "Do not assume its deadline was extended" in said


def test_a_lost_renewal_reply_does_not_promise_an_extended_hold() -> None:
    response = tool_result({"state": "unknown", "cmd": "lamp-2"}, action="renew")
    text = getattr(response.content[1], "text", "")
    assert "Do not send cmd lamp-2 again" in text
    assert "nm_observe mode=command" in text and "running hold alone" in text
