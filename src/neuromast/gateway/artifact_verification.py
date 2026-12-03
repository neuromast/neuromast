"""Fixed, offline verification shared by the simulator and its authority."""

import base64
import json
from collections.abc import Callable, Mapping
from typing import Any, cast

from jsonschema import Draft202012Validator

from ..contract.canonical import Json, canonical_json, digest
from ..sim import artifacts as sim
from ..sim.plant import FW, MANIFEST
from .holds import HOLD_TYPES, hold_cost
from .records import Grant, errors, record_bytes
from .routines import inputs_for, step_args
from .times import parse_iso

PACKAGES = sim.packages()
PACKAGE_NAMES = {digest(data): name for name, (_, data) in PACKAGES.items()}
_MANIFEST = digest(MANIFEST)

ThingLookup = Callable[[str], dict[str, Any] | None]


def is_sim_plant(thing: Mapping[str, Any]) -> bool:
    """Require the simulator's pinned firmware and manifest in the installed description."""
    site = thing["nm:site"]
    return thing["version"]["model"] == sim.PLANT and (site["fw"], site["manifest"]) == (
        FW,
        _MANIFEST,
    )


def target_allowed(grant: Grant, artifact: Mapping[str, Any], thing: Mapping[str, Any]) -> bool:
    if not is_sim_plant(thing):
        return False
    properties = thing["properties"]
    installation = thing["nm:site"]["installation"]
    subjects = grant["subjects"]
    if artifact["kind"] == "model":
        return sim.RAW in properties and (
            properties[sim.RAW].get("nm:site", {}).get("subject", installation) in subjects
        )
    if artifact["kind"] == "routine" and not any(
        s["do"] == "write" and s["target"].rpartition("/")[0] == thing["id"]
        for s in artifact["routine"]["steps"]
    ):
        return False
    return installation in subjects or any(
        p.get("nm:site", {}).get("subject") in subjects for p in properties.values()
    )


def evaluated_metadata(kind: str, evaluation: Mapping[str, Json]) -> dict[str, Json]:
    suite = sim.DATASET if kind == "model" else f"sim-{kind}-check"
    return {"suite": suite, "mode": "simulated", "report": evaluation["report"]}


def _routine_passes(routine: Mapping[str, Any], grant: Grant, lookup: ThingLookup) -> bool:
    """Independently check the inert plan against installed inputs, outputs and bounds."""
    if "act" not in grant["scopes"] or grant["principal"] != routine["author"]:
        return False
    effects = {effect["target"]: effect for effect in grant["effects"]}
    try:
        bounds = inputs_for(routine, {}), inputs_for(routine, {}, worst=True)
        stops: set[str] = set()
        on_ms = elapsed = 0
        for step in routine["steps"]:
            verb = step["do"]
            if verb == "wait":
                elapsed += step["ms"]
                continue
            if verb == "stop":
                if step["scope"] not in stops:
                    return False
                continue
            ref = step["fact"] if verb == "check" else step["target"]
            thing_id, _, name = ref.rpartition("/")
            thing = lookup(thing_id)
            if thing is None or not is_sim_plant(thing):
                return False
            if verb == "check":
                prop = thing["properties"].get(name, {})
                if prop.get("nm:kind") != "measured" or not (
                    ref == step["producer"] and ref in grant["attention"]["inputs"]
                ):
                    return False
                continue
            action = thing["actions"][name]
            effect = effects[ref]
            site, limits = action["nm:site"], action["nm:limits"]
            if (
                site["class"] != "benign"
                or site["budget_key"] != effect["budget_key"]
                or action["nm:type"] == "run"
                or (action["nm:type"] in HOLD_TYPES and not effect["holds"])
            ):
                return False
            validator = Draft202012Validator(action["input"] | {"additionalProperties": False})
            values = [step_args(step, extreme) for extreme in bounds]
            if any(not cast(Any, validator).is_valid(args) for args in values):
                return False
            cost = max(hold_cost(action, args, limits["max_window_ms"]) for args in values)
            on_ms += cost
            elapsed += cost + limits["settle_ms"]
            stops.add(f"{thing_id}/{action['nm:stop']}")
    except (KeyError, TypeError, ValueError):
        return False
    return (
        bool(stops)
        and on_ms <= routine["max_cost"].get("on_ms", 0)
        and (elapsed <= routine["max_run_ms"])
    )


def evaluate(
    artifact: Mapping[str, Any], data: bytes, grant: Grant, lookup: ThingLookup
) -> dict[str, Json]:
    if artifact["kind"] != "routine":
        return sim.evaluate(artifact, json.loads(data))
    passed = _routine_passes(artifact["routine"], grant, lookup)
    metrics: dict[str, Json] = {"network_off": True, "passed": passed}
    return metrics | {"report": sim.report_digest(str(artifact["digest"]), metrics)}


def verify_request(
    message: Mapping[str, Any], grant: Grant | None, lookup: ThingLookup, now: int
) -> str:
    """Resolve and hash exact bytes, then compare the requested replay with our own."""
    if (
        grant is None
        or "build" not in grant["scopes"]
        or "revoked" in grant
        or parse_iso(grant["expires"]) <= now
        or message.get("scope") != "build"
        or not isinstance(message.get("data"), str)
    ):
        raise ValueError("invalid artifact approval request")
    artifact = message["record"]
    if (
        errors(artifact, "artifact.schema.json")
        or artifact["state"] != "evaluated"
        or "approval" in artifact
        or (artifact["kind"] == "routine") != ("routine" in artifact)
        or (artifact["kind"] == "model") != ("model" in artifact)
    ):
        raise ValueError("invalid artifact approval record")
    kind, source = artifact["kind"], artifact["source"]
    target = message["target"]
    thing = lookup(target)
    if (
        thing is None
        or artifact.get("target") != target
        or not target_allowed(grant, artifact, thing)
    ):
        raise ValueError("invalid artifact approval target")

    received = base64.b64decode(message["data"], validate=True)
    identity = digest(received)
    if kind == "routine":
        routine = artifact["routine"]
        exact = record_bytes(routine)
        expected_id = f"artifact:{routine['id'].removeprefix('routine:')}"
        if (
            identity != routine.get("digest")
            or source != routine["author"]
            or (parse_iso(routine["expires"]) <= now)
        ):
            raise ValueError("invalid routine artifact")
    else:
        package = PACKAGES.get(source)
        if (
            package is None
            or package[0] != kind
            or (kind == "model" and artifact["model"] != source)
        ):
            raise ValueError("unknown simulator artifact")
        exact = package[1]
        expected_id = f"artifact:{identity}"
    if (
        received != exact
        or identity != artifact["digest"]
        or artifact["id"] != expected_id
        or artifact["bytes"] != len(exact)
        or artifact["provenance"] != "provenanced"
        or artifact.get("media") != "application/json"
    ):
        raise ValueError("artifact bytes or identity do not match")
    report = evaluate(artifact, exact, grant, lookup)
    if (
        not report["passed"]
        or canonical_json(message.get("evaluation")) != canonical_json(report)
        or artifact.get("evaluated") != evaluated_metadata(kind, report)
    ):
        raise ValueError("artifact evaluation does not match")
    return identity
