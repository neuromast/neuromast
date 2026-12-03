"""Inert simulator packages and the fixed, offline evaluator that interprets them."""

from collections.abc import Mapping
from typing import Any

from ..contract.canonical import Json, canonical_json, digest

DATASET = "sim-soil-labelled"
PLANT = "nm-sim-plant@1.0.0"
FACT = "moisture_alert"
RAW = "soil_raw"

# Scripted labelled readings of the simulated soil probe.
_LABELLED = ((19000, False), (25000, False), (28000, True), (32000, True))
_BASELINE = 27000
_MODELS = {
    "sim-soil-baseline@1": _BASELINE,
    "sim-soil-alternate@1": 27500,
    "sim-soil-regression@1": 30000,
    "sim-soil-sensitive@1": 24500,
}
_FIRMWARE = "sim-plant-firmware@1"


def packages() -> dict[str, tuple[str, bytes]]:
    """Pinned data packages for the simulated plant worker."""
    models = {
        name: (
            "model",
            canonical_json(
                {
                    "name": name,
                    "runtime": "sim-soil-threshold@1",
                    "input": {"format": "uint16", "ref": RAW},
                    "preprocess": "identity",
                    "crop": None,
                    "classes": ["normal", "dry"],
                    "decoder": "dry-if-at-or-above",
                    "weights": {"threshold": threshold},
                }
            ),
        )
        for name, threshold in _MODELS.items()
    }
    return models | {
        _FIRMWARE: (
            "firmware",
            canonical_json({"name": _FIRMWARE, "model": PLANT, "image": "simulated"}),
        )
    }


def evaluate(artifact: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Json]:
    """Run a bounded replay over local data using built-in code with no I/O."""
    result: dict[str, Json] = {"network_off": True, "passed": True}
    if artifact["kind"] == "model":
        predictions = [infer(payload, raw) for raw, _ in _LABELLED]
        misses = sum(
            expected and not predicted
            for (_, expected), predicted in zip(_LABELLED, predictions, strict=True)
        )
        false_alarms = sum(
            not expected and predicted
            for (_, expected), predicted in zip(_LABELLED, predictions, strict=True)
        )
        baseline_errors = sum((raw >= _BASELINE) != expected for raw, expected in _LABELLED)
        result |= {
            "dataset": DATASET,
            "misses": misses,
            "false_alarms": false_alarms,
            "baseline_won": baseline_errors < misses + false_alarms,
            "passed": misses + false_alarms == 0,
        }
    result["report"] = report_digest(str(artifact["digest"]), result)
    return result


def report_digest(artifact: str, report: Mapping[str, Json]) -> str:
    """Bind an offline report to the exact simulated artifact it describes."""
    metrics = {name: value for name, value in report.items() if name != "report"}
    return digest(
        canonical_json({"artifact": artifact, "mode": "simulated", "evaluation": metrics})
    )


def infer(payload: Mapping[str, Any], raw: int) -> bool:
    """Run the simulator's pinned threshold decoder over one soil reading."""
    return raw >= int(payload["weights"]["threshold"])
