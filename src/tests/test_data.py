"""Check generated draft data and validate every vector body."""

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.canonical import canonical_json, digest
from neuromast.contract.messages import REASONS, RETRIES
from neuromast.data import read_json
from neuromast.sim.plant import FW, MANIFEST

from . import schemas
from .support import DESIGN, KEYS, SERIAL, VECTORS, jsonl

FIXTURES = VECTORS / "fixtures"
RECORDS: dict[str, str] = json.loads((FIXTURES / "records" / "INDEX.json").read_text())["records"]
FIXTURE_SCHEMAS = {
    ".manifest.json": "manifest.schema.json",
    ".installed.json": "installed-description.schema.json",
    ".driver.json": "driver.schema.json",
    ".config.json": "driver-config.schema.json",
}
DIGESTED = ("objective", "rule-notify", "rule-acting", "rule-camera-notify", "grant", "routine")


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("folder", ["schemas", "registry", "vectors"])
def test_package_data_has_not_drifted(folder: str) -> None:
    if not DESIGN.is_dir():
        pytest.skip("design/v0.5 is absent: src/ stands alone and has no source to compare")
    packaged = Path(str(files("neuromast.data").joinpath(folder)))
    actual, draft = tree(packaged), tree(DESIGN / folder)
    name = "receipt.schema.json"
    if folder == "schemas" and actual[name] != draft[name]:
        receipt = json.loads(actual.pop(name))
        original = json.loads(draft.pop(name))
        own_authority = next(
            clause
            for clause in receipt["allOf"]
            if "authority" in clause["then"].get("properties", {})
        )
        own_authority["if"]["required"].remove("outcome")
        assert own_authority["if"].pop("not") == {"required": ["action"]}
        assert receipt["properties"].pop("action")["const"] == "stop"
        assert receipt["allOf"].pop()["if"] == {"required": ["action"]}
        assert receipt == original
    assert actual == draft


def test_sim_fixture_has_not_drifted() -> None:
    assert (FIXTURES / "nm-sim-plant.manifest.json").read_bytes() == MANIFEST
    assert digest(MANIFEST) == KEYS["fixtures"]["manifest"]
    assert KEYS["fixtures"]["fw"] == FW


@pytest.mark.parametrize("name", schemas.NAMES)
def test_schema_is_a_schema(name: str) -> None:
    schemas.check_metaschema(name)


def test_reasons_are_the_refusal_schema_s() -> None:
    properties = read_json("schemas/refusal.schema.json")["properties"]
    assert list(REASONS) == properties["reason"]["enum"]
    assert list(RETRIES) == properties["retry"]["enum"]


def check_message(row: dict[str, Any], envelope: str) -> None:
    message = json.loads(row["json"])
    assert schemas.errors(message, envelope) == []
    if "error" in message:
        assert row["schema"] == "refusal"
        assert schemas.errors(message["error"]["data"], "refusal.schema.json") == []
    else:
        body = message["params"] if "method" in message else message["result"]
        assert schemas.errors(body, "methods.schema.json", row["schema"]) == []


@pytest.mark.parametrize("row", SERIAL, ids=lambda row: str(row["n"]))
def test_serial_vector_fits_its_schema(row: dict[str, Any]) -> None:
    check_message(row, "message.schema.json")


@pytest.mark.parametrize("row", jsonl("stdio-instrument.jsonl"), ids=lambda row: str(row["n"]))
def test_stdio_vector_fits_its_schema(row: dict[str, Any]) -> None:
    if row["expect"] != "no_reply":
        check_message(row, "message-stdio.schema.json")


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.json")), ids=lambda path: path.name)
def test_fixture_fits_its_schema(path: Path) -> None:
    schema = next(v for k, v in FIXTURE_SCHEMAS.items() if path.name.endswith(k))
    assert schemas.errors(json.loads(path.read_text()), schema) == []


@pytest.mark.parametrize("name", sorted(RECORDS))
def test_record_fits_its_schema(name: str) -> None:
    record = json.loads((FIXTURES / "records" / name).read_text())
    assert schemas.errors(record, RECORDS[name]) == []


def test_every_record_is_indexed() -> None:
    assert sorted([*RECORDS, "INDEX.json"]) == sorted(
        p.name for p in (FIXTURES / "records").iterdir()
    )


@pytest.mark.parametrize("name", (*DIGESTED, "grant-reader"))
def test_record_digest_is_over_its_canonical_form(name: str) -> None:
    record = json.loads((FIXTURES / "records" / (name + ".json")).read_text())
    unsigned = ("revision", "digest", "state", "approval", "tuned")
    body = {k: v for k, v in record.items() if k not in unsigned}
    assert record["digest"] == digest(canonical_json(body))
