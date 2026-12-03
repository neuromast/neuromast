"""The listed schemas stand alone and judge every scripted record as design/v0.5's files do."""
# jsonschema ships no type information.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

import json
from importlib.resources import files
from typing import Any

import pytest
from fake_gateway import RECORDS
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from neuromast.data import read_json
from neuromast.mcp.catalogue import BY_NAME, TOOLS, bundle

_ROOT = files("neuromast.data").joinpath("schemas")
_NAMES = [f.name for f in _ROOT.iterdir() if f.name.endswith(".json")] + [
    "tools/" + f.name for f in _ROOT.joinpath("tools").iterdir()
]
_REGISTRY: Registry[Any] = Registry().with_resources(
    (read_json("schemas/" + n)["$id"], Resource.from_contents(read_json("schemas/" + n)))
    for n in _NAMES
)
_INDEX: dict[str, str] = json.loads((RECORDS / "INDEX.json").read_text())["records"]
CASES = sorted((record, schema) for record, schema in _INDEX.items() if schema.startswith("tools/"))


def _variants(instance: dict[str, Any]) -> list[Any]:
    """The record, and broken copies: each member dropped, and one unknown member added."""
    dropped = [{k: v for k, v in instance.items() if k != key} for key in instance]
    return [instance, *dropped, {**instance, "unknown_member": 1}]


def _schema(path: str) -> dict[str, Any]:
    name = path.removeprefix("tools/").removesuffix(".json")
    if name.endswith(".result"):
        return BY_NAME[name.removesuffix(".result")].output_schema
    return BY_NAME[name].input_schema


@pytest.mark.parametrize(("record", "path"), CASES)
def test_a_listed_schema_judges_each_record_as_the_design_files_do(record: str, path: str) -> None:
    original = Draft202012Validator(read_json("schemas/" + path), registry=_REGISTRY)
    listed = Draft202012Validator(_schema(path))
    instance = json.loads((RECORDS / record).read_text())
    assert listed.is_valid(instance)
    for variant in _variants(instance):
        assert listed.is_valid(variant) == original.is_valid(variant)


@pytest.mark.parametrize("spec", TOOLS, ids=[spec.name for spec in TOOLS])
def test_every_listed_schema_is_valid_and_resolves_inside_itself(spec: Any) -> None:
    for schema in (spec.input_schema, spec.output_schema):
        Draft202012Validator.check_schema(schema)
        text = json.dumps(schema)
        assert "$id" not in text and ".schema.json" not in text
        for name in schema.get("$defs", {}):
            assert f'"#/$defs/{name}"' in text


def test_a_bundle_keeps_only_what_the_tool_reaches() -> None:
    assert sorted(bundle("tools/nm_request.json")["$defs"]) == ["methods.args"]
    assert sorted(bundle("tools/nm_evidence.result.json")["$defs"]) == ["refusal"]


def test_hints_and_scopes_come_from_the_registry() -> None:
    registry = read_json("registry/tools.json")["tools"]
    assert [spec.name for spec in TOOLS] == [entry["name"] for entry in registry]
    for spec, entry in zip(TOOLS, registry, strict=True):
        hints = spec.annotations.model_dump(by_alias=True, exclude_none=True)
        assert {k: v for k, v in hints.items() if k != "title"} == entry["annotations"]
        assert spec.scopes == frozenset(entry["scopes"])
