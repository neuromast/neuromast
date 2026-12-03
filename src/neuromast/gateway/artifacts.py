"""Digest-addressed simulated artifacts and their outputs-inhibited installation slots."""

import base64
import json
from collections.abc import Mapping
from typing import Any, cast

from ..contract.canonical import digest
from ..contract.messages import Result
from ..sim import artifacts as sim
from .admission import AuthorityClient
from .artifact_verification import (
    PACKAGE_NAMES,
    PACKAGES,
    evaluate,
    evaluated_metadata,
    is_sim_plant,
)
from .artifact_verification import target_allowed as allowed_artifact_target
from .driver_host import DriverHost
from .journal import Entry, Journal
from .records import Fact, Grant, errors, record_bytes, refusal
from .state import WorldState
from .times import parse_iso

_SHADOW = ("shadow", "checked")


class _Refused(Exception):
    def __init__(self, reason: str, field: str, retry: str = "never", **facts: object) -> None:
        self.data = refusal(reason, retry, field=field, **facts)


class Artifacts:
    """Store the exact bytes in the journal and use only simulated, non-actuating slots."""

    def __init__(self, journal: Journal, drivers: DriverHost, authority: AuthorityClient) -> None:
        self.journal, self.drivers, self.authority = journal, drivers, authority

    def installed_routine_digest(self, thing: str) -> str:
        """Return the selected digest for a rule's target. Verify it before running."""
        slot = self.journal.last("artifact_slot", f"{thing}/routine")
        return str(slot.body["digest"]) if slot is not None else ""

    def installed_routine(self, principal: str, ident: str, identity: str) -> dict[str, Any] | None:
        """Resolve an exact replayed routine from its approved installation on every target."""
        entry = self.journal.last("artifact_blob", identity)
        if entry is None:
            return None
        artifact: dict[str, Any] = entry.body["artifact"]
        if (
            artifact["id"] != ident
            or artifact["kind"] != "routine"
            or artifact["source"] != principal
            or errors(artifact, "artifact.schema.json")
        ):
            return None
        routine: dict[str, Any] = artifact["routine"]
        try:
            exact = self._bytes(entry)
        except _Refused:
            return None
        if (
            routine["author"] != principal
            or routine["digest"] != identity
            or record_bytes(routine) != exact
            or not self._routine_tested(artifact)
        ):
            return None
        targets = {
            step["target"].rpartition("/")[0] for step in routine["steps"] if step["do"] == "write"
        }
        if not targets:
            return None
        approvals = self.authority.approvals()
        for target in targets:
            slot = self.journal.last("artifact_slot", f"{target}/routine")
            described = self._sim_description(target)
            if (
                slot is None
                or slot.body["digest"] != identity
                or slot.body["phase"] != "active"
                or slot.body["principal"] != principal
                or described is None
                or not is_sim_plant(described)
                or self._approval(artifact, target, slot.body, approvals) is None
            ):
                return None
        return routine | {"state": "tested"}

    def call(self, grant: Grant, params: Mapping[str, Any]) -> dict[str, Any]:
        action = str(params.get("action"))
        try:
            if errors(params, "tools/nm_artifact.json"):
                raise _Refused("denied", "params")
            result = self._call(grant, action, params)
        except _Refused as error:
            result = {"refused": error.data}
        return result | {"action": action, "journal_rev": self.journal.head()}

    def _call(self, grant: Grant, action: str, params: Mapping[str, Any]) -> dict[str, Any]:
        principal = grant["principal"]
        if action == "stage":
            entry = self._stage(principal, str(params["kind"]), str(params["source"]))
        else:
            entry = self.journal.last("artifact_blob", str(params["digest"]))
            if entry is None or not self._visible(entry, principal):
                raise _Refused("unsupported", "digest")
        artifact: dict[str, Any] = entry.body["artifact"]
        data = self._bytes(entry)
        if action == "evaluate":
            return self._evaluate(entry, grant, data, params.get("dataset"))
        if action == "install":
            return self._install(grant, entry, str(params["target"]), str(params["approval"]))
        return {"artifact": self._view(artifact, principal)}

    def _stage(self, principal: str, kind: str, source: str) -> Entry:
        routine = None
        if kind == "routine":
            routine = next(
                (
                    e.body
                    for e in reversed(self.journal.entries(kinds=("routine",)))
                    if e.body["digest"] == source and e.body["author"] == principal
                ),
                None,
            )
            if routine is None or errors(routine, "routine.schema.json"):
                raise _Refused("unsupported", "source")
            data = record_bytes(routine)
            if digest(data) != source:
                raise _Refused("fault", "digest")
            name = principal
        else:
            name = PACKAGE_NAMES.get(source, source)
            package = PACKAGES.get(name)
            if package is None or package[0] != kind:
                raise _Refused("unsupported", "source")
            _, data = package
        identity = digest(data)
        existing = self.journal.last("artifact_blob", identity)
        if existing is not None:
            if existing.body["artifact"]["kind"] != kind or not self._visible(existing, principal):
                raise _Refused("denied", "digest")
            return existing
        artifact: dict[str, Any] = {
            "id": f"artifact:{identity}",
            "kind": kind,
            "digest": identity,
            "bytes": len(data),
            "media": "application/json",
            "source": name,
            "provenance": "provenanced",
            "state": "staged",
        }
        body: dict[str, Any] = {"artifact": artifact, "data": base64.b64encode(data).decode()}
        if routine is not None:
            artifact["id"] = f"artifact:{routine['id'].removeprefix('routine:')}"
            artifact["routine"] = routine
        if kind == "model":
            artifact["model"] = name
            # The draft requires evaluation metadata even in a staged model record.
            evaluation = sim.evaluate(artifact, json.loads(data))
            artifact["evaluated"] = evaluated_metadata(kind, evaluation)
            body["evaluation"] = evaluation
        return self.journal.append("artifact_blob", body, key=identity)

    @staticmethod
    def _visible(entry: Entry, principal: str) -> bool:
        record = entry.body["artifact"]
        return record["kind"] != "routine" or record["source"] == principal

    @staticmethod
    def _bytes(entry: Entry) -> bytes:
        artifact = entry.body["artifact"]
        try:
            data = base64.b64decode(entry.body["data"], validate=True)
        except (ValueError, TypeError):
            raise _Refused("fault", "digest") from None
        if (
            digest(data) != entry.key
            or artifact["digest"] != entry.key
            or artifact["bytes"] != len(data)
        ):
            raise _Refused("fault", "digest")
        return data

    def _evaluate(
        self, blob: Entry, grant: Grant, data: bytes, dataset: str | None
    ) -> dict[str, Any]:
        artifact = blob.body["artifact"]
        kind, identity = artifact["kind"], str(artifact["digest"])
        suite = sim.DATASET if kind == "model" else f"sim-{kind}-check"
        if dataset is not None and dataset != suite:
            raise _Refused("unsupported", "dataset")
        existing = self.journal.last("artifact_eval", identity)
        if existing is None:
            if kind == "routine" and not self._routine_tested(artifact):
                raise _Refused("prereq", "routine", "after_owner")
            evaluation = blob.body.get("evaluation") or evaluate(
                artifact, data, grant, self._sim_description
            )
            existing = self.journal.append(
                "artifact_eval",
                {"evaluation": evaluation, "evaluated": evaluated_metadata(kind, evaluation)},
                key=identity,
            )
        view = self._view(artifact, grant["principal"])
        result = {"artifact": view, "evaluation": existing.body["evaluation"]}
        return result | {"where": "console"} if existing.body["evaluation"]["passed"] else result

    def _routine_tested(self, artifact: Mapping[str, Any]) -> bool:
        routine = artifact["routine"]
        return any(
            e.body["digest"] == artifact["digest"] and e.body["principal"] == routine["author"]
            for e in self.journal.entries(kinds=("asked",), key=routine["id"])
        )

    def _sim_description(self, target: str) -> dict[str, Any] | None:
        link = self.drivers.links.get(target)
        return link.description if link is not None and link.simulated else None

    def _model_subject(self, target: str) -> str:
        description = self.drivers.links[target].description
        prop = description["properties"][sim.RAW]
        return str(prop.get("nm:site", {}).get("subject", description["nm:site"]["installation"]))

    def _require_inhibition(self, target: str) -> None:
        link = self.drivers.links[target]
        reply = self.drivers.call(target, "health", {})
        if (
            not isinstance(reply, Result)
            or errors(reply.result, "methods.schema.json", "health.result")
            or reply.result["boot"] != link.session.boot
            or reply.result["fw"] != link.description["nm:site"]["fw"]
        ):
            raise _Refused("unavailable", "health", "after_owner")
        domains = {action["nm:stop"] for action in link.description["actions"].values()}
        # Health lists leases for holds only. Latches also preempt pulses and block new writes.
        if reply.result["leases"] or not domains.issubset(cast(list[str], reply.result["latched"])):
            raise _Refused("prereq", "outputs_inhibited", "after_owner")

    def _install(self, grant: Grant, blob: Entry, target: str, approval_id: str) -> dict[str, Any]:
        artifact: dict[str, Any] = blob.body["artifact"]
        principal = grant["principal"]
        description = self._sim_description(target)
        if description is None or not allowed_artifact_target(grant, artifact, description):
            raise _Refused("denied", "target", "after_owner")
        identity = str(artifact["digest"])
        evaluated = self.journal.last("artifact_eval", identity)
        if evaluated is None or not evaluated.body["evaluation"]["passed"]:
            raise _Refused("prereq", "evaluation")
        evaluated_record = artifact | {
            "state": "evaluated",
            "evaluated": evaluated.body["evaluated"],
            "target": target,
        }
        installation = {"digest": identity, "approval": approval_id, "principal": principal}
        if (
            self._approval(evaluated_record, target, installation, self.authority.approvals())
            is None
        ):
            try:
                self.authority.ask(
                    "artifact",
                    "build",
                    principal,
                    target,
                    evaluated_record,
                    evaluation=evaluated.body["evaluation"],
                    data=blob.body["data"],
                )
            except ValueError:
                raise _Refused("denied", "evaluation", "after_owner") from None
            raise _Refused("denied", "approval", "after_owner")
        self._require_inhibition(target)
        model = artifact["kind"] == "model"
        key = f"{target}/{artifact['kind']}"
        history = self.journal.entries(kinds=("artifact_slot",), key=key)
        slot = history[-1] if history else None
        if not any(all(e.body[k] == v for k, v in installation.items()) for e in history):
            if model and slot is not None and slot.body["phase"] in _SHADOW:
                raise _Refused("busy", "target", "later", retry_after_ms=1000)
            selected = installation | {"target": target, "phase": "shadow" if model else "active"}
            if model:
                selected["subject"] = self._model_subject(target)
            slot = self.journal.append("artifact_slot", selected, key=key)
        assert slot is not None
        current = all(slot.body[k] == v for k, v in installation.items()) and (
            slot.body["phase"] != "failed"
        )
        installed = evaluated_record | {
            "state": "installed" if current else "approved",
            "approval": approval_id,
        }
        result: dict[str, Any] = {
            "artifact": installed,
            "target": target,
            "approval": approval_id,
            "outputs_inhibited": True,
        }
        if model:
            result["shadow"] = current and slot.body["phase"] in _SHADOW
        return result

    def _view(self, artifact: dict[str, Any], principal: str) -> dict[str, Any]:
        identity = artifact["digest"]
        evaluation = self.journal.last("artifact_eval", identity)
        if evaluation is None:
            return artifact
        view = artifact | {"state": "evaluated", "evaluated": evaluation.body["evaluated"]}
        if not evaluation.body["evaluation"]["passed"]:
            return view
        approvals = self.authority.approvals()
        slots = {e.key: e.body for e in self.journal.entries(kinds=("artifact_slot",))}
        for a in approvals:
            if a.get("principal") != principal:
                continue
            target = str(a["target"])
            installation = {"digest": identity, "principal": principal, "approval": a["id"]}
            if self._approval(artifact, target, installation, (a,)) is None:
                continue
            view = view | {"target": target, "state": "approved", "approval": a["id"]}
            slot = slots.get(f"{target}/{artifact['kind']}")
            if slot is not None and slot["approval"] == a["id"] and slot["phase"] != "failed":
                return view | {"state": "installed"}
        return view

    def _approval(
        self,
        artifact: Mapping[str, Any],
        target: str,
        slot: Mapping[str, Any],
        approvals: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    ) -> str | None:
        for approval in approvals:
            if (
                approval["id"] == slot["approval"]
                and approval["kind"] == "artifact"
                and approval["scope"] == "build"
                and approval["subject"] == artifact["id"]
                and approval["subject_digest"] == artifact["digest"]
                and approval.get("principal") == slot["principal"]
                and approval["target"] == target
                and "revoked" not in approval
                and parse_iso(approval["expires"]) > self.journal.clock()
            ):
                return str(approval["id"])
        return None

    def tick(self, state: WorldState) -> set[tuple[str, str]]:
        """Run approved data-only models and return inputs invalidated before rule evaluation."""
        slots = {
            str(e.key): e
            for e in self.journal.entries(kinds=("artifact_slot",))
            if str(e.key).endswith("/model")
        }
        if not slots:
            return set()
        approvals = self.authority.approvals()
        invalidated: set[tuple[str, str]] = set()
        for key, slot in slots.items():
            target = str(slot.body["target"])
            raw = state.latest(f"{target}/{sim.RAW}")
            link = self.drivers.links.get(target)
            if (
                link is None
                or not link.simulated
                or link.health != "ok"
                or link.description["version"]["model"] != sim.PLANT
            ):
                raw = None
            healthy_input = (
                raw is not None
                and raw.get("simulated")
                and raw["state"] == "fresh"
                and raw["subject"] == slot.body["subject"]
                and type(raw["value"]) is int
                and 0 <= raw["value"] <= 65535
            )
            data = self._approved_model(target, slot, approvals)
            phase = slot.body["phase"]
            if phase == "failed" or not healthy_input or data is None:
                if phase != "failed":
                    slot = self.journal.append(
                        "artifact_slot", slot.body | {"phase": "failed"}, key=key
                    )
                invalidated.update(self._blind(state, target, slot))
                if healthy_input:
                    self._rollback(key, slot, approvals)
                continue

            assert raw is not None
            prediction = sim.infer(data, raw["value"])
            if phase == "checked" and self._outputs_inhibited(target):
                invalidated.update(self._blind(state, target, slot, replacement=True))
                self.journal.append("artifact_slot", slot.body | {"phase": "active"}, key=key)
            elif phase in _SHADOW:
                invalidated.update(self._serve_incumbent(state, raw, slot, approvals))
                if phase == "shadow":
                    self.journal.append(
                        "artifact_slot",
                        slot.body | {"phase": "checked", "shadow_prediction": prediction},
                        key=key,
                    )
                continue
            state.model_sample(raw, sim.FACT, f"model:{slot.body['digest']}", prediction)
        return invalidated

    def _serve_incumbent(
        self, state: WorldState, raw: Fact, slot: Entry, approvals: list[dict[str, Any]]
    ) -> set[tuple[str, str]]:
        history = self.journal.entries(upto=slot.rev - 1, kinds=("artifact_slot",), key=slot.key)
        incumbent = next((e for e in reversed(history) if e.body["phase"] not in _SHADOW), None)
        if incumbent is None or incumbent.body["phase"] != "active":
            return set()
        target = str(incumbent.body["target"])
        data = self._approved_model(target, incumbent, approvals)
        producer = f"model:{incumbent.body['digest']}"
        if data is None:
            return state.blind_models(
                f"{target}/{sim.RAW}", raw["subject"], sim.FACT, {producer}, why="model_health"
            )
        state.model_sample(raw, sim.FACT, producer, sim.infer(data, raw["value"]))
        return set()

    def _approved_model(
        self, target: str, slot: Entry, approvals: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        blob = self.journal.last("artifact_blob", slot.body["digest"])
        if (
            blob is None
            or self._approval(blob.body["artifact"], target, slot.body, approvals) is None
        ):
            return None
        try:
            data = self._bytes(blob)
        except _Refused:
            return None
        name = PACKAGE_NAMES.get(str(blob.key))
        if name is None or PACKAGES[name] != ("model", data):
            return None
        return json.loads(data)

    def _blind(
        self, state: WorldState, target: str, slot: Entry, *, replacement: bool = False
    ) -> set[tuple[str, str]]:
        previous = next(iter(self._previous_models(slot)), None)
        producers = {f"model:{previous.body['digest']}"} if previous else set[str]()
        if not replacement:
            producers.add(f"model:{slot.body['digest']}")
        return state.blind_models(
            f"{target}/{sim.RAW}",
            str(slot.body["subject"]),
            sim.FACT,
            producers,
            why="model_replaced" if replacement else "model_health",
        )

    def _rollback(self, key: str, failed: Entry, approvals: list[dict[str, Any]]) -> None:
        """Try a previously healthy digest, preserving its original live target approval."""
        target = str(failed.body["target"])
        fallback = next(
            (
                e
                for e in self._previous_models(failed)
                if self._approved_model(target, e, approvals) is not None
            ),
            None,
        )
        if fallback is not None and self._outputs_inhibited(target):
            self.journal.append("artifact_slot", fallback.body | {"phase": "shadow"}, key=key)

    def _outputs_inhibited(self, target: str) -> bool:
        try:
            self._require_inhibition(target)
        except _Refused:
            return False
        return True

    def _previous_models(self, slot: Entry) -> list[Entry]:
        return [
            e
            for e in reversed(
                self.journal.entries(upto=slot.rev - 1, kinds=("artifact_slot",), key=slot.key)
            )
            if e.body["phase"] == "active" and e.body["digest"] != slot.body["digest"]
        ]
