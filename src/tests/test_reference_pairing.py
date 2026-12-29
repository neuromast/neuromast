"""The generated reference must keep the operating rules beside the wire fields."""

from pathlib import Path

import pytest

from neuromast.mcp.catalogue import BY_NAME
from tests.schemas import SCHEMAS, errors

REFERENCE = Path(__file__).resolve().parents[1] / "docs" / "reference"


def page(name: str) -> str:
    return (REFERENCE / f"{name}.md").read_text(encoding="utf-8")


def test_pairing_requires_exclusive_serial_access() -> None:
    """The message envelope covers multiple transports. Pairing has a tighter scope."""
    pair = page("device/pair")
    assert "| Draft bindings | serial only |" in pair
    assert "tcp" not in pair.lower() and "mqtt" not in pair.lower()
    assert "authority service" in pair and "exclusive access" in pair
    assert "window" in pair and "owner" in pair and "log" in pair


def test_live_write_forms_follow_the_transport() -> None:
    common = {"ref": "lamp", "cmd": "example", "args": {"for_ms": 10}, "rev": 1}
    live = common | {"adm": {"nonce": "0" * 16, "end": 100}}
    tagged = live | {"auth": "0" * 32}
    for definition in ("write.params", "write.params_stdio"):
        assert errors(common, "methods.schema.json", definition)
        assert not errors(common | {"dry": True}, "methods.schema.json", definition)
        assert errors(tagged | {"dry": True}, "methods.schema.json", definition)
    assert errors(live, "methods.schema.json", "write.params")
    assert not errors(tagged, "methods.schema.json", "write.params")
    assert not errors(live, "methods.schema.json", "write.params_stdio")
    assert errors(tagged, "methods.schema.json", "write.params_stdio")
    before, after = page("device/write").split("### write.params_stdio")
    assert "requires both `adm` and `auth`" in before
    for form in (before, after):
        assert "live write before dispatch" in form
        assert "A dry run records a receipt afterward" in form
    assert "omit `auth`" in after
    assert "| `auth` |" not in after.partition("## Results")[0]


def test_renewal_uses_the_existing_hold_and_its_own_admission() -> None:
    renewal = page("device/renew")
    assert "same `ref` and `cmd`" in renewal
    assert "tag over the renewal" in renewal and "tag over the write" not in renewal
    assert "lease_end" in renewal and "(health.md)" in renewal
    request = page("tools/nm_request")
    description = BY_NAME["nm_request"].listing(False).description
    assert description is not None
    for text in (description, request):
        assert "renew" in text and "original cmd" in text
        assert "a fresh cmd" in text and "Never repeat an uncertain action" in text
        assert "distinct cmd for each new call" not in text
    assert "renewal" in page("refusals")


@pytest.mark.parametrize(
    "name", ["device/write", "device/renew", "tools/nm_request", "tools/nm_routine"]
)
def test_output_limits_and_their_evidence_are_available_in_text(name: str) -> None:
    text = page(name)
    assert "Simulated checks only" in text
    assert "local stop" in text and "safe state" in text
    assert "independent controller" in text and "owner must approve" in text
    assert "safety.md#four-safety-requirements" in text


@pytest.mark.parametrize("name", ["device/stop", "tools/nm_request", "refusals"])
def test_an_unconfirmed_stop_directs_the_reader_to_the_local_stop(name: str) -> None:
    assert "use the local stop immediately" in page(name).lower()


def test_stop_precedes_the_journal() -> None:
    text = page("device/stop")
    assert "before recording a receipt" in text
    assert "journalled before dispatch" not in text


def test_evidence_release_and_stop_refusals_can_leave_records() -> None:
    evidence = page("tools/nm_evidence")
    assert "retrieval" in evidence and "changes nothing" not in evidence
    for name in ("tools/nm_observe", "refusals"):
        text = page(name)
        assert "scope is not recorded" not in text
        assert "stop refusal" in text
    assert "already be latched" in page("tools/nm_artifact")


def test_method_tables_describe_conditional_fields_and_invalid_request_ids() -> None:
    assert "`handle` with `part`" in page("device/read")
    assert "`scope`, `latched` and `rev`" in page("device/event")
    assert "`manifest` and `window_ms`" in page("device/describe")
    for method in (REFERENCE / "device").glob("*.md"):
        assert "null only when a parse error" not in method.read_text(encoding="utf-8")


def test_patterns_with_alternatives_remain_copyable() -> None:
    stop = SCHEMAS["methods.schema.json"]["$defs"]["stop.params"]
    assert f"`{stop['properties']['scope']['pattern']}`" in page("device/stop")
    for name, tool in BY_NAME.items():
        text = page(f"tools/{name}")
        for schema in (tool.input_schema, tool.output_schema):
            for field in schema["properties"].values():
                pattern = str(field.get("pattern", ""))
                if "|" in pattern:
                    assert f"`{pattern}`" in text
    assert page("cli").count("`--soil COUNT` or `--soil open`") == 2
