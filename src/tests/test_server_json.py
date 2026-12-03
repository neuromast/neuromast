"""D8: server.json, the MCP registry entry, checked offline against a vendored schema subset.

Nothing here downloads the schema or runs the server: the subset below is held in this file, and
the package arguments are parsed by `neuromast.cli` with the serve step replaced.
"""
# pyright: basic

import argparse
import json
import re
import shlex
import tomllib
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft7Validator, FormatChecker

from neuromast import cli

SRC = Path(__file__).resolve().parents[1]
SERVER: dict[str, Any] = json.loads((SRC / "server.json").read_text(encoding="utf-8"))
PROJECT: dict[str, Any] = tomllib.loads((SRC / "pyproject.toml").read_text(encoding="utf-8"))
README = (SRC / "README.md").read_text(encoding="utf-8")

SCHEMA_URL = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


def _with_input(extra: dict[str, Any]) -> dict[str, Any]:
    return {"allOf": [{"$ref": "#/definitions/InputWithVariables"}, extra]}


def _transport(name: str, *required: str) -> dict[str, Any]:
    properties: dict[str, Any] = {"type": {"type": "string", "enum": [name]}}
    if "url" in required:
        properties |= {"url": {"type": "string"}, "headers": {"type": "array"}}
    return {"type": "object", "required": ["type", *required], "properties": properties}


# A subset of the 2025-12-11 server.json schema (draft-07) for the PyPI registration.
# Remotes, icons, repository, `_meta` and environment variables are left out.
# `test_the_subset_covers_every_field` fails if server.json starts to use one.
SCHEMA: dict[str, Any] = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "$id": SCHEMA_URL,
    "$ref": "#/definitions/ServerDetail",
    "definitions": {
        "Input": {
            "type": "object",
            "properties": {
                "description": {"type": "string"},
                "isRequired": {"type": "boolean"},
                "format": {"type": "string", "enum": ["string", "number", "boolean", "filepath"]},
                "value": {"type": "string"},
                "isSecret": {"type": "boolean"},
                "default": {"type": "string"},
                "choices": {"type": "array", "items": {"type": "string"}},
            },
        },
        "InputWithVariables": {
            "allOf": [
                {"$ref": "#/definitions/Input"},
                {
                    "type": "object",
                    "properties": {
                        "variables": {
                            "type": "object",
                            "additionalProperties": {"$ref": "#/definitions/Input"},
                        }
                    },
                },
            ]
        },
        "PositionalArgument": _with_input(
            {
                "type": "object",
                "required": ["type"],
                "properties": {
                    "type": {"type": "string", "enum": ["positional"]},
                    "valueHint": {"type": "string"},
                    "isRepeated": {"type": "boolean"},
                },
                "anyOf": [{"required": ["value"]}, {"required": ["valueHint"]}],
            }
        ),
        "NamedArgument": _with_input(
            {
                "type": "object",
                "required": ["type", "name"],
                "properties": {
                    "type": {"type": "string", "enum": ["named"]},
                    "name": {"type": "string"},
                    "isRepeated": {"type": "boolean"},
                },
            }
        ),
        "Argument": {
            "anyOf": [
                {"$ref": "#/definitions/PositionalArgument"},
                {"$ref": "#/definitions/NamedArgument"},
            ]
        },
        "LocalTransport": {
            "anyOf": [
                _transport("stdio"),
                _transport("streamable-http", "url"),
                _transport("sse", "url"),
            ]
        },
        "Package": {
            "type": "object",
            "required": ["registryType", "identifier", "version", "transport"],
            "properties": {
                "registryType": {"type": "string"},
                "registryBaseUrl": {"type": "string", "format": "uri"},
                "identifier": {"type": "string"},
                "version": {"type": "string", "minLength": 1, "not": {"const": "latest"}},
                "fileSha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "runtimeHint": {"type": "string"},
                "transport": {"$ref": "#/definitions/LocalTransport"},
                "runtimeArguments": {"type": "array", "items": {"$ref": "#/definitions/Argument"}},
                "packageArguments": {"type": "array", "items": {"$ref": "#/definitions/Argument"}},
            },
        },
        "ServerDetail": {
            "type": "object",
            "required": ["name", "description", "version"],
            "properties": {
                "$schema": {"type": "string", "format": "uri"},
                "name": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 200,
                    "pattern": "^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$",
                },
                "title": {"type": "string", "minLength": 1, "maxLength": 100},
                "description": {"type": "string", "minLength": 1, "maxLength": 100},
                "version": {"type": "string", "maxLength": 255},
                "packages": {"type": "array", "items": {"$ref": "#/definitions/Package"}},
            },
        },
    },
}
VALIDATOR = Draft7Validator(SCHEMA, format_checker=FormatChecker())


def _properties(definition: str) -> set[str]:
    """Every property a definition names, through its `allOf` parts and their references."""
    node = SCHEMA["definitions"][definition]
    names = set(node.get("properties", {}))
    for part in node.get("allOf", []):
        if "$ref" in part:
            names |= _properties(part["$ref"].rsplit("/", 1)[1])
        names |= set(part.get("properties", {}))
    return names


def _package() -> dict[str, Any]:
    (package,) = SERVER["packages"]
    return package


def _argv() -> list[str]:
    """The fixed argv tokens a registry client passes to the entry point."""
    arguments = _package()["packageArguments"]
    assert all(argument["type"] == "positional" for argument in arguments)
    return [argument["value"] for argument in arguments]


def _parse(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> argparse.Namespace:
    """Parse `argv` with the real `neuromast` parser, stopping before anything is served."""
    seen: list[argparse.Namespace] = []

    def served(args: argparse.Namespace) -> int:
        seen.append(args)
        return 0

    monkeypatch.setattr(cli, "_serve", served)
    assert cli.main(argv) == 0
    (args,) = seen
    return args


def test_server_json_names_the_vendored_schema() -> None:
    Draft7Validator.check_schema(SCHEMA)
    assert SERVER["$schema"] == SCHEMA["$id"] == SCHEMA_URL


def test_server_json_is_valid_under_the_subset() -> None:
    assert [error.message for error in VALIDATOR.iter_errors(SERVER)] == []


def test_the_subset_covers_every_field() -> None:
    assert set(SERVER) <= _properties("ServerDetail")
    for package in SERVER["packages"]:
        assert set(package) <= _properties("Package")
        for argument in package.get("packageArguments", []):
            kind = "PositionalArgument" if argument["type"] == "positional" else "NamedArgument"
            assert set(argument) <= _properties(kind)


def _break(path: tuple[str | int, ...], value: Any) -> dict[str, Any]:
    broken = deepcopy(SERVER)
    node: Any = broken
    for key in path[:-1]:
        node = node[key]
    if value is None:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return broken


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("name",), "neuromast"),
        (("description",), "x" * 101),
        (("version",), None),
        (("packages", 0, "transport"), None),
        (("packages", 0, "transport"), {"type": "tcp"}),
        (("packages", 0, "transport"), {"type": "streamable-http"}),
        (("packages", 0, "version"), "latest"),
        (("packages", 0, "packageArguments", 0), {"type": "positional"}),
        (("packages", 0, "packageArguments", 1), {"type": "positional"}),
    ],
)
def test_the_subset_refuses_a_broken_entry(path: tuple[str | int, ...], value: Any) -> None:
    assert list(VALIDATOR.iter_errors(_break(path, value)))


def test_identifier_and_version_equal_pyproject() -> None:
    project = PROJECT["project"]
    package = _package()
    assert package["registryType"] == "pypi"
    assert package["identifier"] == project["name"]
    assert package["version"] == SERVER["version"] == project["version"]
    # `uvx <identifier>` runs the console script of the same name.
    assert package["runtimeHint"] == "uvx"
    assert project["scripts"][package["identifier"]] == "neuromast.cli:main"


def test_package_arguments_resolve_to_a_cli_subcommand_and_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = _argv()
    assert argv == ["serve", "--sim"]
    args = _parse(monkeypatch, argv)
    assert args.command == "serve"
    transport = "streamable-http" if args.http else "stdio"
    assert _package()["transport"]["type"] == transport
    assert args.sim is True


@pytest.mark.parametrize("argv", [["serve", "--simulated"], ["server", "--sim"]])
def test_a_renamed_subcommand_or_flag_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    monkeypatch.setattr(cli, "_serve", lambda args: 0)
    with pytest.raises(SystemExit) as stopped:
        cli.main(argv)
    assert stopped.value.code == 2
    assert "usage: neuromast" in capsys.readouterr().err


def test_the_readme_run_lines_match() -> None:
    identifier = _package()["identifier"]
    (line,) = re.findall(r"(?m)^claude mcp add .*$", README)
    words = shlex.split(line)
    command = words[words.index("--") + 1 :]
    assert command[command.index(identifier) + 1 :] == _argv()
    assert f"`uv run {shlex.join([identifier, *_argv()])}`" in README
    # The registry's PyPI ownership check looks for this line in the package README.
    assert f"mcp-name: {SERVER['name']}" in README
