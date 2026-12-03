"""Validate wire messages and fixtures against the packaged schemas."""

from collections.abc import Mapping
from functools import cache
from importlib.resources import files
from typing import Protocol, cast

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from neuromast.data import read_json

BASE = "https://neuromast.example/schemas/v0.5/"


class Validator(Protocol):
    def is_valid(self, instance: object) -> bool: ...


@cache
def _registry() -> Registry[Mapping[str, object] | bool]:
    root = files("neuromast.data").joinpath("schemas")
    names = [p.name for p in root.iterdir() if p.name.endswith(".json")]
    names.extend("tools/" + p.name for p in root.joinpath("tools").iterdir())
    return Registry[Mapping[str, object] | bool]().with_resources(
        (schema["$id"], Resource.from_contents(schema))
        for name in names
        for schema in [read_json("schemas/" + name)]
    )


@cache
def _validator(name: str, definition: str) -> Validator:
    ref = BASE + name + (f"#/$defs/{definition}" if definition else "")
    return cast(
        Validator,
        Draft202012Validator({"$ref": ref}, registry=_registry(), format_checker=FormatChecker()),
    )


def valid(value: object, name: str, definition: str = "") -> bool:
    """Check a value without fetching schemas over the network."""
    return _validator(name, definition).is_valid(value)
