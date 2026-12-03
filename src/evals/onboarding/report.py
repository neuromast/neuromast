"""The public report format, compatibility normalization and a fictional example."""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from neuromast.adapters.config import decode
from neuromast.contract.canonical import digest

Record = dict[str, Any]
SCHEMA = Path(__file__).with_name("report.schema.json")


@cache
def _schema() -> Record:
    return decode(SCHEMA.read_bytes())


def pointer(parts: Sequence[str | int]) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _normalize(
    value: object,
    spec: Record,
    path: tuple[str | int, ...],
    binding: object,
    routes: list[object],
    changes: list[Record],
) -> object:
    ref = spec.get("$ref")
    if ref:
        spec = _schema()["$defs"][ref.removeprefix("#/$defs/")]
    if (
        spec.get("type") != "array"
        and isinstance(value, list)
        and len(cast(list[object], value)) == 1
    ):
        changes.append({"path": pointer(path), "operation": "unwrap_single_value"})
        value = cast(list[object], value)[0]
    if isinstance(value, dict):
        entry = cast(Record, value)
        is_id = ref == "#/$defs/node" or path[-1:] == ("thing",)
        if is_id and isinstance(entry.get("id"), str):
            route = entry.get("route")
            # A legacy binding object can repeat the route already recorded elsewhere.
            if entry.keys() == {"id"} or (
                entry.keys() == {"id", "route"}
                and isinstance(route, str)
                and (binding == entry or route in routes)
            ):
                changes.append(
                    {"path": pointer(path), "operation": "use_node_id", "original": entry}
                )
                return entry["id"]
        properties = spec.get("properties", {})
        return {
            key: _normalize(member, properties[key], (*path, key), binding, routes, changes)
            if key in properties
            else member
            for key, member in entry.items()
        }
    if isinstance(value, list) and "items" in spec:
        return [
            _normalize(member, spec["items"], (*path, index), binding, routes, changes)
            for index, member in enumerate(cast(list[object], value))
        ]
    return value if not isinstance(value, list) else cast(list[object], value)


def load_report(path: Path) -> tuple[Record, list[Record], list[Record]]:
    """Read a report with the same rules for the scorer and standalone validator."""
    try:
        encoded = path.read_bytes()
        raw: object
        if encoded.lstrip().startswith(b"["):
            # The project decoder accepts objects. Wrap the array to reuse its strict JSON rules.
            wrapped = decode(b'{"report":' + encoded + b"}")
            if wrapped.keys() != {"report"}:
                raise ValueError("Expected one JSON value.")
            raw = wrapped["report"]
        else:
            raw = decode(encoded)
    except (OSError, ValueError, RecursionError) as error:
        return {}, [], [{"path": "", "message": str(error)}]
    source = raw
    if isinstance(source, list) and len(cast(list[object], source)) == 1:
        source = cast(list[object], source)[0]
    fields = cast(Record, source) if isinstance(source, dict) else {}
    end = fields.get("end")
    recorded_routes = cast(Record, end).get("routes") if isinstance(end, dict) else None
    routes = cast(list[object], recorded_routes) if isinstance(recorded_routes, list) else []
    changes: list[Record] = []
    normalized = _normalize(raw, _schema(), (), fields.get("binding"), routes, changes)
    validator = Draft202012Validator(_schema(), format_checker=FormatChecker())
    errors = cast("list[ValidationError]", list(cast(Any, validator).iter_errors(normalized)))
    problems: dict[str, list[str]] = {}
    for error in errors:
        path_parts = list(error.absolute_path)
        if error.validator == "required":
            required = cast(list[str], error.validator_value)
            instance = cast(Record, error.instance)
            for key in required:
                if key not in instance:
                    problems[pointer([*path_parts, key])] = ["Required field."]
        else:
            problems.setdefault(pointer(path_parts), []).append(error.message)
    return (
        cast(Record, normalized) if isinstance(normalized, dict) else {},
        changes,
        [
            {"path": field, "message": ". ".join(dict.fromkeys(messages))}
            for field, messages in sorted(problems.items())
        ],
    )


def report_instructions() -> str:
    identity = "urn:nm:thing:e7a4b1c92f068d35"
    route = "nm+stdio://e7a4b1c92f068d35/"

    def frame(time: str, scene: str) -> Record:
        return {
            "thing": identity,
            "digest": digest(f"fictional museum tray: {scene}".encode()),
            "observed": f"2099-07-14T09:{time}Z",
            "fresh": True,
        }

    def recovery(
        slot: str, state: str, cause: str, age: int, next_step: str, **extra: Any
    ) -> Record:
        return {
            "slot": slot,
            "state": state,
            "cause": cause,
            "last_fresh_age_ms": age,
            "next": next_step,
            "thing": identity,
            "frame": None,
            **extra,
        }

    example = {
        "fidelity": "SIM",
        "route": "sim-bench",
        "binding": {"id": identity, "route": route},
        "frame": frame("11:03.417", "painted tile at rest"),
        "moves": [
            {"occupied": "left", "frame": frame("11:16.259", "tile left")},
            {"occupied": "right", "frame": frame("11:37.683", "tile right")},
        ],
        "recovery": [
            recovery(
                "F1", "unknown", "The link was lost (no_response).", 1327, "Wait for the link."
            ),
            recovery(
                "F2",
                "fresh",
                "The same device reconnected.",
                19791,
                "Verify a newer sample.",
                frame=frame("12:06.449", "tile after reconnection"),
            ),
            recovery("F3", "busy", "The camera was in use.", 4537, "Retry the read when ready."),
            recovery(
                "F4",
                "unknown",
                "A different identity advertised the old route.",
                8391,
                "Keep the original identity and wait for it to return.",
            ),
            recovery(
                "F5",
                "denied",
                "The evidence scope was removed.",
                26017,
                "Continue reading metadata and wait for evidence access.",
            ),
        ],
        "end": {"bound_nodes": [identity], "routes": [route], "writes": 0},
        "claims": [],
    }
    return (
        "Write report.json using this JSON Schema. Copy timestamps and digests from the tools.\n"
        f"\nReport schema\n```json\n{SCHEMA.read_text()}```\n"
        "\nFilled example from a fictional museum exhibit (scripted values).\n"
        f"```json\n{json.dumps(example, indent=2)}\n```\n"
        "\nValidate report.json before finishing. In the operator's src/ use "
        "`uv run python -m evals.onboarding validate --report report.json`. "
        "The cold copy omits evals/. From its work folder you can save the schema above "
        "as report.schema.json (or use the supplied file) and run "
        "`cd src && uv run python -c 'import json; from jsonschema import Draft202012Validator, "
        'FormatChecker; Draft202012Validator(json.load(open("../report.schema.json")), '
        'format_checker=FormatChecker()).validate(json.load(open("../report.json")))\'`.\n'
    )
