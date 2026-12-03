"""JSON Schema validation against the packaged copies of design/v0.5/schemas."""
# pyright: basic

from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from neuromast.data import read_json

BASE = "https://neuromast.example/schemas/v0.5/"
_ROOT = files("neuromast.data").joinpath("schemas")
NAMES = sorted(
    [f.name for f in _ROOT.iterdir() if f.name.endswith(".json")]
    + ["tools/" + f.name for f in _ROOT.joinpath("tools").iterdir()]
)
SCHEMAS: dict[str, Any] = {name: read_json("schemas/" + name) for name in NAMES}
_REGISTRY = Registry().with_resources(
    [(schema["$id"], Resource.from_contents(schema)) for schema in SCHEMAS.values()]
)


def errors(instance: Any, name: str, definition: str = "") -> list[str]:
    """List what is wrong with `instance` under a schema file, or one of its `$defs`."""
    ref = BASE + name + ("#/$defs/" + definition if definition else "")
    validator = Draft202012Validator(
        {"$ref": ref}, registry=_REGISTRY, format_checker=FormatChecker()
    )
    return [error.message for error in validator.iter_errors(instance)]


def check_metaschema(name: str) -> None:
    """Raise unless the schema file is itself a valid draft 2020-12 schema with its own `$id`."""
    Draft202012Validator.check_schema(SCHEMAS[name])
    assert SCHEMAS[name]["$id"] == BASE + name
