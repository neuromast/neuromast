"""Bind local supervision to one gateway generation and physical output (H1-X2).

The gateway can announce a restart and report completed readback. Neither operation
can create presence. Only a local gesture *after* recovery can do that. Keep the
recovery phase in the authority database across repeated crashes, but never keep
gestures across authority processes.
"""

import os
from collections.abc import Mapping
from typing import Any

from ..contract.canonical import digest
from .authority_catalogue import Catalogue
from .holds import HOLD_TYPES
from .times import Clock, parse_iso


class Supervision(Catalogue):
    monotonic: Clock
    _presence: dict[tuple[str, str], tuple[str | None, int, str]]

    def _supervision_request(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Called in the authority transaction after advancing the signed lifetimes."""
        if message["op"] == "gateway_start":
            return self._start_gateway(set(message["things"]), set(message["interrupted"]))
        generation = str(message["generation"])
        if message["op"] == "recovered":
            return {"ready": self._recovered(generation, message["budget_key"])}
        confirmed = self._supervised(generation, message["principal"], message["target"])
        return {"confirmed": confirmed}

    def _generation(self, key: str) -> tuple[str | None, str]:
        row = self.db.execute(
            "SELECT generation, phase FROM supervision WHERE budget_key = ?", (key,)
        ).fetchone()
        return (row[0], row[1]) if row else (None, "normal")

    def _has_admissions(self, key: str) -> bool:
        """After _advance_admissions, include every live reservation, renewal and settling time."""
        return any(
            self.db.execute(
                "SELECT 1 FROM output_tally o JOIN admission_life a USING (id) "
                "WHERE o.target = ? AND a.deadline IS NOT NULL",
                (target,),
            ).fetchone()
            for target in self._aliases(key)
        )

    def _start_gateway(self, things: set[str], interrupted: set[str]) -> dict[str, Any]:
        """Rotate the generation for serial holds on these installations, including aliases."""
        generation = os.urandom(16).hex()
        keys: set[str] = set()
        for thing in self._all("things"):
            if thing.get("nm:site", {}).get("binding") == "stdio/nm05":
                continue
            for action in thing.get("actions", {}).values():
                key = action["nm:site"]["budget_key"]
                if action["nm:type"] in HOLD_TYPES and (
                    thing["id"] in things or key in interrupted
                ):
                    keys.add(key)
        recovering: list[str] = []
        for key in sorted(keys):
            _, phase = self._generation(key)
            if key in interrupted or phase != "normal" or self._has_admissions(key):
                recovering.append(key)
                phase = "recovering"
            self.db.execute(
                "INSERT OR REPLACE INTO supervision VALUES (?, ?, ?)", (key, generation, phase)
            )
        # No approval option issued against an earlier generation may confirm the new one.
        for pending in self._all("pending") if keys else ():
            if pending["kind"] == "presence" and not self.current_prompt(pending):
                self.db.execute("DELETE FROM pending WHERE id = ?", (pending["id"],))
        return {"generation": generation, "recovering": recovering}

    def _recovered(self, generation: str, key: str) -> bool:
        """A stale gateway cannot reopen an output, nor can readback shorten a signed lease."""
        current, phase = self._generation(key)
        if generation != current or self._has_admissions(key):
            return False
        if phase == "recovering":
            self.db.execute("UPDATE supervision SET phase = 'ready' WHERE budget_key = ?", (key,))
        return True

    def _target_generation(self, target: str) -> tuple[str | None, str]:
        action = self._action(target)
        return self._generation(action["nm:site"]["budget_key"]) if action else (None, "normal")

    def current_prompt(self, pending: dict[str, Any]) -> bool:
        generation, phase = self._target_generation(pending["target"])
        return phase != "recovering" and generation == pending.get("generation")

    def _queue_presence(self, principal: str, target: str) -> None:
        generation, phase = self._target_generation(target)
        stamp = self._grant_stamp(principal)
        if phase == "recovering" or stamp is None:
            return
        ident = f"pending:presence:{digest(f'{principal}/{target}'.encode())[7:39]}"
        self._put(
            "pending",
            ident,
            {
                "id": ident,
                "kind": "presence",
                "principal": principal,
                "grant_stamp": stamp,
                "target": target,
                "generation": generation,
                "after_restart": phase == "ready",
            },
        )

    def _record_presence(self, principal: str, target: str) -> None:
        action = self._action(target)
        if action is None:
            return
        key = action["nm:site"]["budget_key"]
        generation, phase = self._generation(key)
        stamp = self._grant_stamp(principal)
        if phase == "recovering" or stamp is None:
            return
        self._presence[principal, target] = generation, self.monotonic(), stamp

    def _admitted(self, key: str) -> None:
        """Keep recovery durable until the first new signature, even after a gesture."""
        self.db.execute("UPDATE supervision SET phase = 'normal' WHERE budget_key = ?", (key,))

    def _presence_at(self, principal: str, target: str) -> int | None:
        gesture = self._presence.get((principal, target))
        if gesture is None or gesture[2] != self._grant_stamp(principal):
            return None
        generation, phase = self._target_generation(target)
        return gesture[1] if generation == gesture[0] and phase != "recovering" else None

    def _supervised(self, generation: str, principal: str, target: str) -> bool:
        """Check the exact principal and target before queuing a verified console prompt."""
        grant = self._grant(principal)
        action = self._action(target)
        if (
            action is None
            or grant is None
            or "act" not in grant["scopes"]
            or "revoked" in grant
            or parse_iso(grant["expires"]) <= self.clock()
            or not any(e["target"] == target for e in grant["effects"])
        ):
            return False
        current, phase = self._target_generation(target)
        if current != generation or phase == "recovering":
            return False
        present = self._presence_at(principal, target)
        if present is not None and (
            0 <= self.monotonic() - present < action["nm:site"]["on_loss"]["within_ms"]
        ):
            return True
        self._queue_presence(principal, target)
        return False
