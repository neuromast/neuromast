"""The eight tools as MCP lists them: registry scopes and hints, whole schemas, descriptions."""

import json
import posixpath
from dataclasses import dataclass
from importlib.resources import files
from typing import Any, cast

import mcp_types as types
from jsonschema import Draft202012Validator

from neuromast.data import read_json
from neuromast.gateway.inventory import extend_result_schema

from .seam import Scope

_DROPPED = ("$id", "$schema", "$comment", "$defs")


def bundle(path: str) -> dict[str, Any]:
    """Load `schemas/<path>` with every `$ref` it reaches copied into its own `$defs`.

    MCP clients resolve a `$ref` only inside the schema document, so the cross-file references
    of design/v0.5 become `#/$defs/<file>[.<def>]`, holding only what the tool reaches.
    """
    defs: dict[str, Any] = {}
    root = _inline(extend_result_schema(path, read_json("schemas/" + path)), path, defs)
    for name in ("$id", "$comment"):
        root.pop(name, None)
    if defs:
        root["$defs"] = dict(sorted(defs.items()))
    return root


def _inline(node: Any, base: str, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_inline(item, base, defs) for item in cast(list[Any], node)]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in cast(dict[str, Any], node).items():
        is_ref = key == "$ref"
        out[key] = "#/$defs/" + _pull(value, base, defs) if is_ref else _inline(value, base, defs)
    return out


def _pull(ref: str, base: str, defs: dict[str, Any]) -> str:
    file, _, pointer = ref.partition("#")
    path = posixpath.normpath(posixpath.join(posixpath.dirname(base), file)) if file else base
    name = posixpath.basename(path).removesuffix(".json").removesuffix(".schema")
    key = name + pointer.replace("/$defs/", ".")
    if key not in defs:
        defs[key] = {}  # placeholder, so a reference cycle ends here
        target: Any = extend_result_schema(path, read_json("schemas/" + path))
        for part in filter(None, pointer.split("/")):
            target = target[part]
        stripped = {k: v for k, v in cast(dict[str, Any], target).items() if k not in _DROPPED}
        defs[key] = _inline(stripped, path, defs)
    return key


@dataclass(frozen=True)
class ToolSpec:
    """One tool: what the registry, the schemas and the descriptions say about it."""

    name: str
    title: str
    description: str
    scopes: frozenset[Scope]
    annotations: types.ToolAnnotations
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    inputs: Draft202012Validator
    outputs: Draft202012Validator

    def listing(self, stop_only: bool) -> types.Tool:
        """The `tools/list` entry; a stop-only principal is told it may call only `stop`."""
        description = self.description
        if stop_only:
            description += " Your grant holds stop without act: only action stop is allowed."
        return types.Tool(
            name=self.name,
            title=self.title,
            description=description,
            input_schema=self.input_schema,
            output_schema=self.output_schema,
            annotations=self.annotations,
        )


def _load() -> tuple[ToolSpec, ...]:
    text = files("neuromast.mcp").joinpath("descriptions.json").read_text(encoding="utf-8")
    words: dict[str, dict[str, str]] = json.loads(text)
    specs: list[ToolSpec] = []
    for entry in read_json("registry/tools.json")["tools"]:
        name: str = entry["name"]
        hints: dict[str, bool] = entry["annotations"]
        inputs, outputs = bundle(f"tools/{name}.json"), bundle(f"tools/{name}.result.json")
        specs.append(
            ToolSpec(
                name=name,
                title=words[name]["title"],
                description=words[name]["description"],
                scopes=frozenset(entry["scopes"]),
                annotations=types.ToolAnnotations(
                    title=words[name]["title"],
                    read_only_hint=hints.get("readOnlyHint"),
                    destructive_hint=hints.get("destructiveHint"),
                    idempotent_hint=hints.get("idempotentHint"),
                    open_world_hint=hints.get("openWorldHint"),
                ),
                input_schema=inputs,
                output_schema=outputs,
                inputs=Draft202012Validator(inputs),
                outputs=Draft202012Validator(outputs),
            )
        )
    return tuple(specs)


TOOLS: tuple[ToolSpec, ...] = _load()
"""In the registry's order, which is the fixed `tools/list` order."""

BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in TOOLS}
