"""The authority service's installed records: descriptions, routes, grants and approvals.

`Service` in `authority.py` builds on this class. It holds no device keys.
"""

import json
import sqlite3
from collections.abc import Mapping
from typing import Any, cast

from ..contract.canonical import canonical_json, digest
from .artifact_verification import verify_request
from .driver_host import Launch
from .records import Grant, errors, record_digest
from .routes import check_route
from .times import Clock, iso, parse_iso

SELF_ENDING = ("pulse", "show")
# The total names whose period the checks enforce as named: a grant's effect and an
# approval count over a day, an armed window over that window. Any other name is refused.
DAY_TOTALS = ("on_ms_per_day",)
WINDOW_TOTALS = ("on_ms",)


def unenforced(max_total: Mapping[str, Any], names: tuple[str, ...]) -> str | None:
    """The first total name these checks would not enforce with the period it states."""
    return next((name for name in max_total if name not in names), None)


def tunable(action: Mapping[str, Any]) -> bool:
    """SP-21: only a benign, self-ending installed effect may carry `tunable` ranges."""
    return action["nm:site"]["class"] == "benign" and action["nm:type"] in SELF_ENDING


class Catalogue:
    """The owner's installed records, and the reads the checks make of them."""

    db: sqlite3.Connection
    clock: Clock

    def put_thing(self, description: Mapping[str, Any]) -> None:
        """Keep the installed description the owner approved: its sheets and classes.

        DC-1: every ref naming one physical output (its `budget_key`) must resolve to one
        enforcer, across this description and every other installed one. A device, adapter,
        instrument or gateway enforcer belongs to its own thing; a guard is named by its id.
        """
        enforcers: dict[str, set[str]] = {}
        others = [t for t in self._all("things") if t["id"] != description["id"]]
        for thing in [*others, description]:
            for action in thing.get("actions", {}).values():
                site = action["nm:site"]
                enforcer = str(site["enforcer"])
                owner = enforcer if enforcer.startswith("guard:") else f"{thing['id']}#{enforcer}"
                enforcers.setdefault(site["budget_key"], set()).add(owner)
        if any(len(found) > 1 for found in enforcers.values()):
            raise ValueError("one physical output must have exactly one enforcer (DC-1)")
        self._put("things", description["id"], description)
        # Putting the description again is the owner's re-approval of a voided site (DC-17).
        self.db.executemany(
            "DELETE FROM void_sites WHERE target = ?",
            ((f"{description['id']}/{ref}",) for ref in description.get("actions", {})),
        )

    def override_stale_index(self, driver: str) -> None:
        """Record the owner's override for one `driver.json` digest on a stale index (DC-21)."""
        if not driver.startswith("sha256:") or len(driver) != 71:
            raise ValueError("an index override names one driver digest")
        self._put("index_overrides", driver, {"driver": driver, "at": iso(self.clock())})

    def _index_allows(self, plan: Launch, index: Mapping[str, Any] | None) -> bool:
        """DC-21: enabling a write-capable driver needs a fresh catalogue index that lists its
        entry as active, or the owner's recorded override naming it. A driver already enabled
        for this thing keeps running on a stale index, so its readings continue."""
        if self.db.execute(
            "SELECT 1 FROM enabled_drivers WHERE thing = ? AND driver = ?",
            (plan.thing, plan.driver),
        ).fetchone():
            return True
        fresh = (
            index is not None
            and parse_iso(index["expires"]) > self.clock()
            and index["drivers"].get(plan.driver) == "active"
        )
        return fresh or self._get("index_overrides", plan.driver) is not None

    def change_load(self, target: str) -> None:
        """Record that the load attached to an installed output changed (DC-17).

        The output's `nm:site` (and every alias's) is void, even with the maker's manifest
        and the node unchanged, until the owner puts the installed description again.
        """
        action = self._action(target)
        if action is None:
            raise ValueError("a load change must name an installed output")
        self.db.executemany(
            "INSERT OR REPLACE INTO void_sites VALUES (?, ?)",
            ((alias, self.clock()) for alias in self._aliases(action["nm:site"]["budget_key"])),
        )

    def confirm_rule_shadow(self, rule: Mapping[str, Any], started_ms: int, ended_ms: int) -> None:
        """Record an owner's verification of a completed period with the output inhibited."""
        if errors(rule, "rule.schema.json") or not 0 <= started_ms < ended_ms <= self.clock():
            raise ValueError("a valid rule and a completed shadow period are required")
        target = rule["effect"].get("then", {}).get("target")
        action = self._action(target) if target is not None else None
        if action is None:
            raise ValueError("the shadow period must be for an installed output")
        self.db.execute(
            "INSERT OR REPLACE INTO rule_shadows VALUES (?, ?, ?, ?)",
            (record_digest(rule), record_digest(action), started_ms, ended_ms),
        )

    def register_route(self, record: Mapping[str, Any]) -> None:
        """Register a wake route from the owner's local account."""
        checked = check_route(record)
        existing = self._get("routes", checked["id"])
        if existing is not None and existing["quota_account"] != checked["quota_account"]:
            raise ValueError("an existing route keeps its quota account")
        self._put("routes", checked["id"], checked)

    def put_grant(self, grant: Mapping[str, Any]) -> None:
        """Set a grant, after checking it against its schema and digest."""
        if errors(grant, "grant.schema.json") or record_digest(grant) != grant["digest"]:
            raise ValueError("not a grant, or its digest does not recompute")
        for effect in grant["effects"]:
            name = unenforced(effect["max_total"], DAY_TOTALS)
            if name is None and "armed" in effect:
                name = unenforced(effect["armed"]["max_total"], WINDOW_TOTALS)
            if name is not None:
                raise ValueError(f"max_total {name} has no period the authority enforces")
        self._put("grants", grant["id"], grant)

    def put_approval(self, approval: Mapping[str, Any]) -> None:
        """Keep an approval made at the console."""
        if errors(approval, "approval.schema.json"):
            raise ValueError("not an approval")
        name = unenforced(approval.get("max_total", {}), DAY_TOTALS)
        if name is not None:
            raise ValueError(f"max_total {name} has no period the authority enforces")
        if approval["kind"] == "artifact":
            if approval["scope"] != "build" or not any(
                p["kind"] == "artifact"
                and p["record"]["id"] == approval["subject"]
                and all(
                    p[key] == approval[key] for key in ("subject_digest", "target", "principal")
                )
                for p in self.pending()
            ):
                raise ValueError("artifact approval requires an exact verified digest and target")
            self.db.execute("INSERT INTO verified_artifact_approvals VALUES (?)", (approval["id"],))
            self.db.execute(
                "INSERT INTO approvals VALUES (?, ?)", (approval["id"], json.dumps(approval))
            )
            return
        rule_record = next(
            (
                p["record"]
                for p in self.pending()
                if approval["kind"] == p["kind"] == "rule"
                and p["subject_digest"] == approval["subject_digest"]
                and p["target"] == approval["target"]
            ),
            None,
        )
        if approval["kind"] == "rule" and approval["scope"] == "act":
            action = self._action(approval["target"])
            if (
                action is None
                or self._void(approval["target"])
                or action["nm:site"]["class"] != approval["class"]
                or (
                    rule_record is not None
                    and rule_record["effect"].get("then", {}).get("target") != approval["target"]
                )
                or not self._rule_allowed(rule_record, action)
            ):
                raise ValueError("the acting rule is outside the approval matrix")
            if "tunable" in approval and not tunable(action):
                raise ValueError("SP-21: tunable ranges only for a benign, self-ending effect")
        if rule_record is not None and (
            artifact := rule_record["effect"].get("then", {}).get("routine")
        ):
            ident = f"routine:{artifact.removeprefix('artifact:')}"
            approved = {
                a["subject_digest"]
                for a in self._all("approvals")
                if a["kind"] == "routine"
                and a["subject"] == ident
                and a["principal"] == approval["principal"]
                and a["target"] == approval["target"]
                and a["scope"] == "act"
                and "revoked" not in a
                and parse_iso(a["expires"]) > self.clock()
            }
            if len(approved) != 1:
                raise ValueError("approve exactly one routine revision before the rule")
            self.db.execute(
                "INSERT OR IGNORE INTO rule_routines VALUES (?, ?)",
                (approval["id"], approved.pop()),
            )
        self._put("approvals", approval["id"], approval)

    def console_approvals(self) -> list[dict[str, Any]]:
        """The approvals given at the console; an artifact's only once its bytes were verified."""
        verified = {row[0] for row in self.db.execute("SELECT id FROM verified_artifact_approvals")}
        return [a for a in self._all("approvals") if a["kind"] != "artifact" or a["id"] in verified]

    def thing(self, thing: str) -> dict[str, Any] | None:
        """The installed description the owner approved."""
        return self._get("things", thing)

    def _aliases(self, budget_key: str) -> list[str]:
        """Every installed target that names this physical output: aliases resolve to it."""
        return [
            f"{thing['id']}/{ref}"
            for thing in self._all("things")
            for ref, action in thing.get("actions", {}).items()
            if action["nm:site"]["budget_key"] == budget_key
        ]

    def _action(self, target: str) -> dict[str, Any] | None:
        thing, _, ref = target.rpartition("/")
        description = self.thing(thing)
        return None if description is None else description["actions"].get(ref)

    def _void(self, target: str) -> bool:
        """Whether a load change voided this output's site block (DC-17)."""
        return bool(
            self.db.execute("SELECT 1 FROM void_sites WHERE target = ?", (target,)).fetchone()
        )

    def _rule_allowed(self, rule: Mapping[str, Any] | None, action: Mapping[str, Any]) -> bool:
        """Check each possible firing path against the installed output and input identities."""
        hazard = action["nm:site"]["class"]
        if hazard == "benign":
            return True
        if hazard == "injurious" or rule is None:
            return False
        enforcer = action["nm:site"]["enforcer"]
        if enforcer != "instrument" and not enforcer.startswith("guard:"):
            return False
        if (
            self.db.execute(
                "SELECT 1 FROM rule_shadows WHERE digest = ? AND action = ?",
                (record_digest(rule), record_digest(action)),
            ).fetchone()
            is None
        ):
            return False
        if action.get("nm:interlocks"):
            return True
        inputs = rule["inputs"]
        if len({item["id"] for item in inputs}) != len(inputs):
            return False
        qualifying: set[str] = set()
        for item in inputs:
            if item["kind"] != "measured" or item.get("attest") not in ("signed", "attested"):
                continue
            producer, _, ref = item["producer"].rpartition("/")
            description = self.thing(producer)
            if description is None or description["nm:site"]["attest"] not in (
                "signed",
                "attested",
            ):
                continue
            prop = description["properties"].get(ref, {})
            if prop.get("nm:kind") == "measured" and prop.get("nm:type") not in (
                "detect",
                "capture",
            ):
                qualifying.add(item["id"])
        return _covered(rule["condition"], qualifying)

    def _ask(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Queue a record for the console, binding approvals to the subject's digest."""
        record: dict[str, Any] = message["record"]
        kind = message["kind"]
        schema = {
            "rule": "rule.schema.json",
            "routine": "routine.schema.json",
            "artifact": "artifact.schema.json",
            "direct_window": "grant.schema.json",
        }.get(kind)
        if schema is None or errors(record, schema):
            raise ValueError("invalid approval request")
        details: dict[str, Any] = {}
        if kind == "artifact":
            subject_digest = self._artifact_digest(message)
            details = {"evaluation": message["evaluation"], "data": message["data"]}
            # Artifact approval binds the bytes, the principal and the installation target.
            target_digest = digest(
                canonical_json([str(message["target"]), str(message["principal"])])
            )[7:]
            pending_id = f"pending:{record['id']}:{subject_digest[7:]}:{target_digest}"
        else:
            subject_digest = record_digest(record)
            target_digest = digest(str(message["target"]).encode())[7:15]
            binding = digest(f"{message['principal']}:{message['scope']}".encode())[7:15]
            pending_id = f"pending:{record['id']}:{subject_digest[7:19]}:{target_digest}:{binding}"
        pending: dict[str, Any] = {
            "id": pending_id,
            "kind": message["kind"],
            "scope": message["scope"],
            "principal": message["principal"],
            "target": message["target"],
            "record": record,
            "subject_digest": subject_digest,
        }
        if isinstance(message.get("replay"), dict):
            pending["replay"] = message["replay"]
        self._put("pending", pending_id, pending | details)
        return {"pending": pending_id}

    def pending(self) -> list[dict[str, Any]]:
        """What waits at the console."""
        return [p for p in self._all("pending") if self._valid_pending(p)]

    def _valid_pending(self, pending: Mapping[str, Any]) -> bool:
        if pending["kind"] != "artifact":
            return True
        try:
            return self._artifact_digest(pending) == pending["subject_digest"]
        except (KeyError, TypeError, ValueError):
            return False

    def _artifact_digest(self, request: Mapping[str, Any]) -> str:
        return verify_request(request, self._grant(request["principal"]), self.thing, self.clock())

    def _grant(self, principal: str) -> Grant | None:
        for grant in self._all("grants"):
            if grant["principal"] == principal:
                return cast(Grant, grant)
        return None

    def _put(self, table: str, key: str, body: object, raw: bool = False) -> None:
        text = body if raw else json.dumps(body)
        self.db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)", (key, text))

    def _get(self, table: str, key: str) -> dict[str, Any] | None:
        row = self.db.execute(f"SELECT body FROM {table} WHERE id = ?", (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    def _all(self, table: str) -> list[dict[str, Any]]:
        return [json.loads(row[0]) for row in self.db.execute(f"SELECT body FROM {table}")]


def _covered(condition: Mapping[str, Any], qualifying: set[str]) -> bool:
    """An all needs one qualifying conjunct, and an any needs every alternative covered."""
    if "all" in condition:
        return any(_covered(branch, qualifying) for branch in condition["all"])
    if "any" in condition:
        return all(_covered(branch, qualifying) for branch in condition["any"])
    return condition["input"] in qualifying
