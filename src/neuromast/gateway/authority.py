"""The authority service: a separate process that alone holds device keys, grants and approvals.

It checks every admission from its own records (SP-31) and signs one at a time. The gateway
reaches it through the Unix socket operations in `Service.handle`.
Approvals are made only at the console (`console.py`), which this process serves.
"""

import json
import os
import pwd
import sqlite3
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any

from ..contract.authority import Admission, Challenge, admission_deadline, may_readmit
from ..contract.canonical import digest
from ..contract.frame import encode_frame, parse_frame
from ..contract.keys import authority_key, link_key, same_tag, thing_id
from ..contract.messages import Error, Result, encode
from ..contract.tags import auth_tag, pair_proof, renew_tag
from .authority_budget import CALL_FRESH_MS as CALL_FRESH_MS
from .authority_budget import CLASSES as CLASSES
from .authority_budget import SELF_ENDING as SELF_ENDING
from .authority_budget import Budget
from .authority_budget import armed_window as _window
from .authority_routines import RoutineEvidence, RoutineProgress
from .driver_host import Launch, Port, Session, StdioPort, StdioSession, start
from .records import errors, refusal
from .routes import public_route
from .times import Clock, iso, monotonic_clock, parse_iso

_SCHEMA = """
CREATE TABLE IF NOT EXISTS secrets (thing TEXT PRIMARY KEY, s TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS routes (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS things (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS grants (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verified_artifact_approvals (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tally (
    cmd TEXT PRIMARY KEY, key TEXT NOT NULL, at INTEGER NOT NULL, on_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS output_tally (
    id TEXT PRIMARY KEY, target TEXT NOT NULL, principal TEXT NOT NULL, cmd TEXT NOT NULL,
    at INTEGER NOT NULL, deadline INTEGER NOT NULL, boot TEXT NOT NULL, end INTEGER NOT NULL,
    renewal INTEGER NOT NULL, on_ms INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS output_history ON output_tally (target, at);
CREATE TABLE IF NOT EXISTS admission_life (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, epoch TEXT NOT NULL,
    deadline INTEGER, duration INTEGER NOT NULL, settling INTEGER NOT NULL,
    nonce TEXT NOT NULL, rev INTEGER NOT NULL, request TEXT NOT NULL, refused INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS revocations (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS revocation_waits (
    id TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY (id, seq));
CREATE INDEX IF NOT EXISTS revocation_admission ON revocation_waits (seq);
CREATE TABLE IF NOT EXISTS rule_shadows (
    digest TEXT NOT NULL, action TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER NOT NULL,
    PRIMARY KEY (digest, action));
CREATE TABLE IF NOT EXISTS rule_routines (approval TEXT PRIMARY KEY, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS routine_runs (
    cmd TEXT PRIMARY KEY, digest TEXT NOT NULL, principal TEXT NOT NULL,
    inputs TEXT NOT NULL, started INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS routine_targets (
    cmd TEXT NOT NULL, approval TEXT NOT NULL, day INTEGER NOT NULL, PRIMARY KEY (cmd, approval));
CREATE TABLE IF NOT EXISTS routine_charges (
    id TEXT PRIMARY KEY, run TEXT NOT NULL, on_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS shut (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS void_sites (target TEXT PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS index_overrides (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS enabled_drivers (
    thing TEXT NOT NULL, driver TEXT NOT NULL, PRIMARY KEY (thing, driver));
CREATE TABLE IF NOT EXISTS seen (principal TEXT PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reconciliations (id TEXT PRIMARY KEY, body TEXT NOT NULL);
"""
REFUSED_UNUSED = 2
_CLOCK_EPOCH = os.urandom(16).hex()


class Service(Budget):
    """The authority service's records and checks. `handle` is all the gateway can reach."""

    def __init__(
        self,
        path: Path | str,
        clock: Clock,
        rand: Callable[[int], bytes] = os.urandom,
        *,
        monotonic: Clock = monotonic_clock,
    ) -> None:
        if str(path) != ":memory:":
            fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDONLY, 0o600)
            try:
                if os.fstat(fd).st_uid != os.geteuid():
                    raise PermissionError("the authority database must belong to the authority UID")
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.db.executescript(_SCHEMA)
        self.clock = clock
        self.monotonic = monotonic
        self.lock = RLock()
        with self._transaction():
            if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
                self._migrate_admissions()
            self._advance_admissions()
        self.direct_account_isolated = True
        self.agent_uids: frozenset[int] = frozenset()
        self.rand = rand
        self._asked: dict[str, dict[str, Any]] = {}
        self._signed: dict[str, tuple[str, Admission, str]] = {}
        self._adapters: dict[str, tuple[StdioSession, StdioPort, bool]] = {}
        self._adapter_uids: set[int] = set()
        self._programs: dict[str, set[str]] = {}
        self._presence: dict[tuple[str, str], int] = {}
        self._routine_runs: dict[str, RoutineProgress] = {}
        self._routine_evidence = RoutineEvidence(self._routine_source, self.thing, self.monotonic)

    def close(self) -> None:
        """Close this service's records."""
        for _, port, _ in self._adapters.values():
            port.close()
        self.db.close()

    @contextmanager
    def _transaction(self) -> Generator[None]:
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    # The owner's side: the console and local owner commands. No socket operation reaches these.

    def put_secret(self, secret: bytes) -> str:
        """Keep a node's pairing secret `S`; return its thing id."""
        thing = thing_id(secret)
        self._put("secrets", thing, secret.hex(), raw=True)
        return thing

    def confirm_presence(self, principal: str, target: str) -> None:
        """Record a local supervisor gesture after the console verifies it."""
        self._presence[principal, target] = self.monotonic()

    def put_approval(self, approval: Mapping[str, Any]) -> None:
        if approval.get("kind") == "artifact":
            with self._transaction():
                super().put_approval(approval)
        else:
            super().put_approval(approval)

    def revoke(self, table: str, record_id: str) -> str | None:
        """Block signatures now and wait for earlier admissions and leases to die (DC-24)."""
        if table not in ("grants", "approvals"):
            raise ValueError("revoke requires a grant or approval")
        with self._transaction():
            record = self._get(table, record_id)
            if record is None:
                return None
            self._advance_admissions()
            if "revoked" not in record:
                self._put(table, record_id, record | {"revoked": iso(self.clock())})
                self._track_revocation(table, record)
            return self._revocation_state(record_id)

    def revocations(self) -> list[dict[str, str]]:
        """Read the owner's pending and completed revocations."""
        return [
            {"id": record_id, "state": self._revocation_state(record_id)}
            for (record_id,) in self.db.execute("SELECT id FROM revocations ORDER BY id")
        ]

    def set_console_grant(self, grant: Mapping[str, Any]) -> None:
        """Install a new grant or replace a fully revoked revision for the same principal."""
        if errors(grant, "grant.schema.json") or "revoked" in grant:
            raise ValueError("supply an unrevoked grant record")
        with self._transaction():
            self._advance_admissions()
            previous = self._grant(grant["principal"])
            if previous is not None:
                if (
                    previous["id"] != grant["id"]
                    or grant["revision"] <= previous["revision"]
                    or "revoked" not in previous
                    or self._revocation_state(previous["id"]) != "complete"
                ):
                    raise ValueError(
                        "revoke the previous grant, wait for completion, and advance its revision"
                    )
            elif self._get("grants", grant["id"]) is not None:
                raise ValueError("a grant id belongs to its original principal")
            if previous is not None:
                # SP-24: revocation ended the series. An approval bound to the old revision does
                # not carry over, though the digest leaves out `revision`: the owner approves anew.
                for approval in self._all("approvals"):
                    if approval.get("subject") == grant["id"] and "revoked" not in approval:
                        self._put(
                            "approvals", approval["id"], approval | {"revoked": iso(self.clock())}
                        )
            self.put_grant(grant)
            self.db.execute("DELETE FROM revocation_waits WHERE id = ?", (grant["id"],))
            self.db.execute("DELETE FROM revocations WHERE id = ?", (grant["id"],))

    def installed_limits(self) -> dict[str, Any]:
        """Read back the authority's installed output sheets and device limits."""
        return {
            thing["id"]: {
                ref: {
                    "limits": action["nm:limits"],
                    "site": action["nm:site"],
                    "stop": action["nm:stop"],
                    "safe": action["nm:safe"],
                    "void": self._void(f"{thing['id']}/{ref}"),
                }
                for ref, action in thing.get("actions", {}).items()
            }
            for thing in self._all("things")
        }

    def console_records(self) -> list[dict[str, Any]]:
        """The grants the owner can inspect, replace and revoke."""
        return self._all("grants")

    def console_grant(self, record_id: str) -> dict[str, Any] | None:
        return self._get("grants", record_id)

    def record_console_approval(self, approval: Mapping[str, Any]) -> None:
        if self._get("approvals", approval["id"]) is not None:
            raise ValueError("that approval id has already been used")
        self.put_approval(approval)

    def reconcile_run(self, operation: str, action: Mapping[str, Any]) -> dict[str, Any]:
        """Ask the instrument through its private pipe and keep its release or outcome."""
        target, cmd = action["target"], action["cmd"]
        thing, _, ref = target.rpartition("/")
        installed = self._action(target)
        if installed is None or installed["nm:type"] != "run" or thing not in self._adapters:
            raise ValueError("reconciliation requires an attached instrument run output")
        if operation not in ("release", "settle"):
            raise ValueError("unknown reconciliation action")
        session, _, _ = self._adapters[thing]
        params: dict[str, object] = {"ref": ref, "cmd": cmd}
        if operation == "settle" and "starts" in action:
            params["starts"] = action["starts"]
        reply = session.call(f"owner.{operation}", params)
        if not isinstance(reply, Result):
            detail = (
                reply.refusal.data.get("field")
                if isinstance(reply, Error) and reply.refusal
                else None
            )
            raise ValueError(f"instrument reconciliation refused ({detail or 'no outcome'})")
        record_id = json.dumps([target, cmd])
        found = self._get("reconciliations", record_id) or {}
        self._put(
            "reconciliations", record_id, found | dict(reply.result) | {"at": iso(self.clock())}
        )
        return dict(reply.result)

    def queue_windows(self) -> None:
        """Offer unsigned windows from current grants for owner confirmation."""
        for grant in self._all("grants"):
            if "revoked" in grant or parse_iso(grant["expires"]) <= self.clock():
                continue
            for effect in grant["effects"]:
                armed = effect.get("armed")
                if (
                    armed
                    and not self._get("approvals", armed["approval"])
                    and parse_iso(armed.get("through", armed["until"])) > self.clock()
                ):
                    self._ask(
                        {
                            "kind": "direct_window",
                            "scope": "act",
                            "principal": grant["principal"],
                            "target": effect["target"],
                            "record": grant,
                        }
                    )

    def _track_revocation(self, table: str, record: Mapping[str, Any]) -> None:
        record_id = record["id"]
        self.db.execute("INSERT OR IGNORE INTO revocations VALUES (?)", (record_id,))
        targets = (
            [effect["target"] for effect in record["effects"]]
            if table == "grants"
            else [record.get("target")]
        )
        self.db.executemany(
            "INSERT OR IGNORE INTO revocation_waits "
            "SELECT ?, a.seq FROM admission_life a JOIN output_tally o USING (id) "
            "WHERE o.target = ? AND a.deadline IS NOT NULL",
            ((record_id, target) for target in targets),
        )
        if table == "grants":
            # A newer revision of the grant may already have dropped an output.
            self.db.execute(
                "INSERT OR IGNORE INTO revocation_waits "
                "SELECT ?, a.seq FROM admission_life a JOIN output_tally o USING (id) "
                "WHERE o.principal = ? AND a.deadline IS NOT NULL",
                (record_id, record["principal"]),
            )

    def _revocation_state(self, record_id: str) -> str:
        waiting = self.db.execute(
            "SELECT 1 FROM revocation_waits w JOIN admission_life a USING (seq) "
            "WHERE w.id = ? AND a.deadline IS NOT NULL "
            "AND (a.epoch != ? OR a.deadline + a.settling >= ?)",
            (record_id, _CLOCK_EPOCH, self.monotonic()),
        ).fetchone()
        return "pending" if waiting else "complete"

    def start_adapter(
        self,
        plan: Launch,
        workdir: Path,
        *,
        gateway_uid: int,
        simulated: bool = False,
        programs: Mapping[str, list[str]] | None = None,
        index: Mapping[str, Any] | None = None,
    ) -> None:
        """Launch one owner-installed output adapter and retain sole access to its pipes.

        `index` is the driver catalogue's index as last fetched: its `expires` time and the
        status of each entry by `driver.json` digest, as in `{"expires": ..., "drivers":
        {digest: "active" | "withdrawn"}}`.
        """
        thing = self.thing(plan.thing)
        if (
            thing is None
            or thing["nm:site"]["binding"] != "stdio/nm05"
            or not thing["actions"]
            or plan.thing in self._adapters
        ):
            raise PermissionError("adapter must have an owner-installed stdio output description")
        uid = pwd.getpwnam(plan.account).pw_uid if plan.account else os.geteuid()
        if uid in self.agent_uids:
            raise PermissionError("an agent account cannot run an output adapter")
        if not simulated and (uid in (0, gateway_uid, os.geteuid()) or uid in self._adapter_uids):
            raise PermissionError("an output adapter requires its own unprivileged account")
        if not self._index_allows(plan, index):
            raise PermissionError(
                "a write-capable driver needs a fresh catalogue index or an owner override (DC-21)"
            )
        port = start(plan, workdir, "authority", delegate=not simulated)
        session = StdioSession(port)
        try:
            session.hello(plan.thing)
            described = session.call("describe", {})
            site = thing["nm:site"]
            expected = {
                "manifest": site["manifest"],
                "fw": site["fw"],
                "model": thing["version"]["model"],
            }
            if not isinstance(described, Result) or any(
                described.result.get(k) != value for k, value in expected.items()
            ):
                raise PermissionError("adapter identity differs from its installed description")
        except (OSError, ValueError, KeyError):
            port.close()
            raise
        self._adapters[plan.thing] = session, port, simulated
        self.db.execute(
            "INSERT OR IGNORE INTO enabled_drivers VALUES (?, ?)", (plan.thing, plan.driver)
        )
        self._adapter_uids.add(uid)
        for ref, allowed in (programs or {}).items():
            self._programs[f"{plan.thing}/{ref}"] = set(allowed)

    def _adapter_relay(self, message: Mapping[str, Any]) -> dict[str, Any]:
        thing, method = str(message["thing"]), str(message["method"])
        session, _, simulated = self._adapters[thing]
        params: dict[str, object] = message["params"]
        if method == "connect":
            return {"boot": session.boot, "tick": session.tick, "simulated": simulated}
        if method == "notices":
            return {"notices": [encode(n).decode() for n in session.notices()]}
        if method not in ("describe", "read", "health", "stop") and not (
            method == "write" and params.get("dry") is True and not {"adm", "auth"} & params.keys()
        ):
            return {"error": "authority retains live adapter operations"}
        reply = session.call(method, params)
        return {"reply": None if reply is None else encode(reply).decode()}

    def _adapter_execute(self, message: Mapping[str, Any]) -> dict[str, Any]:
        target = str(message["target"])
        thing, _, ref = target.rpartition("/")
        session, _, _ = self._adapters[thing]
        cmd = str(message["cmd"])
        deadline_ms = message.get("deadline_ms")
        if deadline_ms is not None and type(deadline_ms) is not int:
            raise ValueError("adapter deadline must be monotonic milliseconds")
        begun = self._begin(message, adapter=True)
        if "refused" in begun:
            return begun
        challenge_params = dict(begun["challenge"])
        challenge_params.pop("an")
        reply = session.call("challenge", challenge_params)
        if not isinstance(reply, Result):
            self._asked.pop(cmd, None)
            data = (
                dict(reply.refusal.data)
                if isinstance(reply, Error) and reply.refusal
                else refusal(
                    "unavailable",
                    "later",
                    "authority",
                    field="challenge",
                    retry_after_ms=1000,
                )
            )
            return {"refused": data}
        signed = self._sign(cmd, reply.result, adapter=True)
        if "refused" in signed:
            return signed
        renewal = message.get("renew") is True
        params = {"cmd": cmd, "ref": ref, "rev": signed["rev"], "adm": signed["adm"]}
        if not renewal:
            params["args"] = message["args"]
        if deadline_ms is not None and self.monotonic() >= deadline_ms:
            tracked = self._signed.pop(cmd, None)
            if tracked is not None:
                with self._transaction():
                    self._refund(tracked[2])
                    self.db.execute("DELETE FROM admission_life WHERE id = ?", (tracked[2],))
            return {"refused": refusal("expired", "never", "authority", field="expires_ms")}
        applied = session.call("renew" if renewal else "write", params)
        tracked = self._signed.pop(cmd, None)
        if isinstance(applied, Error) and applied.refusal is not None and tracked is not None:
            self._record_refusal(tracked[2], unused=True)
            return {"refused": dict(applied.refusal.data)}
        return {"reply": None if applied is None else encode(applied).decode(), "signed": signed}

    def pair(self, port: Port, model: str, fw: str, manifest: str) -> str:
        """Pair a node in its window, holding its port alone, and keep `S` (section 7, DC-27)."""
        secret = self.rand(32)
        thing = thing_id(secret)
        params = {"v": "nm05", "thing": thing, "s": secret.hex()}
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "pair", "params": params})
        port.write(encode_frame(None, 0, body.encode()))
        for line in port.read().splitlines():
            reply = json.loads(parse_frame(line).body)
            proof = reply.get("result", {}).get("proof")
            if isinstance(proof, str) and same_tag(
                proof, pair_proof(link_key(secret), thing, model, fw, manifest)
            ):
                return self.put_secret(secret)
        raise PermissionError("the node did not prove it holds S for the approved model")

    # The socket: what the gateway may ask.

    def handle(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Answer one request from the gateway."""
        with self.lock:
            return self._handle(message)

    def _handle(self, message: Mapping[str, Any]) -> dict[str, Any]:
        op = message.get("op")
        if op == "hello":
            return {
                "uid": os.geteuid(),
                "pid": os.getpid(),
            }
        if op == "routes":
            url = message.get("webhook_url")
            return {
                "routes": [
                    public_route(route)
                    for route in self._all("routes")
                    if url is None or route.get("webhook_url") == url
                ]
            }
        if op == "grants":
            return {"grants": self._all("grants")}
        if op == "output_starts":
            with self._transaction():
                self._advance_admissions()
                now = self.clock()
                return {
                    "starts": {
                        key: self._output_totals(self._aliases(key), now)[0]
                        for key in message["budget_keys"]
                    }
                }
        if op == "approvals":
            return {"approvals": self.console_approvals()}
        if op == "link_key":
            return {"link": link_key(self._secret(str(message["thing"]))).hex()}
        if op == "adapter_relay":
            return self._adapter_relay(message)
        if op == "adapter_execute":
            return self._adapter_execute(message)
        if op == "reconciliation":
            return (
                self._get("reconciliations", json.dumps([message["target"], message["cmd"]])) or {}
            )
        if op == "seen":
            self._seen(str(message["principal"]))
            return {}
        if op == "routine_start":
            with self._transaction():
                return self._routine_start(message)
        if op in ("routine_step", "routine_ready"):
            index = message.get("step")
            if type(index) is not int:
                return {"refused": refusal("denied", "never", "authority", field="step")}
            return self._routine_progress(str(message["cmd"]), index, write=op == "routine_ready")
        if op == "routine_status":
            return self._routine_status(str(message["cmd"]))
        if op == "routine_end":
            self._routine_runs.pop(str(message["cmd"]), None)
            return {}
        if op == "ask":
            return self._ask(message)
        if op == "begin":
            return self._begin(message)
        if op == "sign":
            return self._sign(str(message["cmd"]), message["result"])
        if op == "settle":
            return self._settle(str(message["cmd"]), message.get("refusal"))
        return {"error": f"unknown op: {op!r}"}

    def _begin(self, message: Mapping[str, Any], *, adapter: bool = False) -> dict[str, Any]:
        """Check the grant, approval, liveness and tally from this service's own records."""
        cmd, target = str(message["cmd"]), str(message["target"])
        thing = self.thing(target.rpartition("/")[0])
        if thing is not None and (thing["nm:site"]["binding"] == "stdio/nm05") != adapter:
            return {"refused": refusal("denied", "after_owner", "authority", field="binding")}
        with self._transaction():
            self._advance_admissions()
            retry = self._retry(message)
            if "refused" in retry:
                return retry
            if retry:
                self.db.execute("SAVEPOINT estimate")
                self._refund(retry["id"])
            pending = self._checks(message)
            if retry:
                self.db.execute("ROLLBACK TO estimate")
                self.db.execute("RELEASE estimate")
            seq = self.db.execute("SELECT MAX(seq) FROM admission_life").fetchone()[0] or 0
        if "refused" in pending:
            return pending
        an = self.rand(8).hex()
        sent = self.monotonic()
        remaining = min(pending["until"] - self.clock(), pending.get("live_until", 2**63) - sent)
        ttl = min(pending["max_window_ms"], remaining * 100 // 101)
        if ttl < 1:
            return {"refused": refusal("expired", "new_admission", "authority", field="adm.end")}
        self._asked[cmd] = {"an": an, "sent": sent, "message": dict(message), "seq": seq}
        return {
            "challenge": {"ref": target.rpartition("/")[2], "cmd": cmd, "ttl_ms": ttl, "an": an}
        }

    def _sign(
        self, cmd: str, result: Mapping[str, Any], *, adapter: bool = False
    ) -> dict[str, Any]:
        """Verify the node's proof and timing (DC-30), charge the tally, then sign one write."""
        received = self.monotonic()
        asked = self._asked.pop(cmd, None)
        if asked is None:
            return {"refused": refusal("expired", "new_admission", "authority", field="cmd")}
        message = asked["message"]
        target = str(message["target"])
        thing, _, ref = target.rpartition("/")
        key = b"" if adapter else authority_key(self._secret(thing))
        try:
            challenge = Challenge(
                asked["an"],
                str(result["nonce"]),
                str(result["boot"]),
                int(result["rev"]),
                int(result["now"]),
                int(result["end"]),
                ref,
                cmd,
                "" if adapter else str(result["proof"]),
            )
        except (KeyError, TypeError, ValueError):
            return {"refused": refusal("auth_failed", "new_admission", "authority", field="proof")}
        if not adapter and not challenge.verifies(key, thing):
            return {"refused": refusal("auth_failed", "new_admission", "authority", field="proof")}
        if ("expect_boot" in message and message["expect_boot"] != challenge.boot) or (
            "expect_rev" in message and message["expect_rev"] != challenge.rev
        ):
            return {"refused": refusal("stale_revision", "never", "authority", field="expect_rev")}
        with self._transaction():
            self._advance_admissions()
            retry = self._retry(message)
            if "refused" in retry:
                return retry
            replaced = self._replace_admissions(target, challenge, asked["seq"])
            if retry and retry["deadline"] is not None and retry["id"] not in replaced:
                return {"refused": refusal("stale_revision", "never", "authority", field="cmd")}
            checked = self._checks(message, challenge)
            if "refused" in checked:
                return checked
            run = self._routine_runs[checked["routine_run"]] if "routine_run" in checked else None
            if run is not None and run.boots.get(thing, challenge.boot) != challenge.boot:
                return {
                    "refused": refusal("stale_revision", "never", "authority", field="expect_boot")
                }
            deadline = admission_deadline(
                asked["sent"], received, challenge.now, challenge.end, checked["max_window_ms"]
            )
            now, elapsed = self.clock(), self.monotonic()
            if (
                deadline is None
                or deadline <= elapsed
                or deadline > checked.get("live_until", 2**63)
                or now + deadline - elapsed > checked["until"]
            ):
                return {
                    "refused": refusal("expired", "new_admission", "authority", field="adm.end")
                }
            renewal = checked["renew"]
            tally_id = f"{cmd}/{challenge.nonce}" if renewal else cmd
            self.db.execute(
                "INSERT INTO tally VALUES (?, ?, ?, ?)",
                (tally_id, checked["key"], now, checked["on_ms"]),
            )
            self.db.execute(
                "INSERT INTO output_tally VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tally_id,
                    target,
                    message["principal"],
                    cmd,
                    now,
                    now + deadline - elapsed,
                    challenge.boot,
                    challenge.end,
                    renewal,
                    checked["on_ms"],
                ),
            )
            self.db.execute("DELETE FROM admission_life WHERE id = ?", (tally_id,))
            self.db.execute(
                "INSERT INTO admission_life "
                "(id, epoch, deadline, duration, settling, nonce, rev, request, refused) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (
                    tally_id,
                    _CLOCK_EPOCH,
                    deadline,
                    deadline - received,
                    checked["settling"],
                    challenge.nonce,
                    challenge.rev,
                    _command_request(message),
                ),
            )
            if "rule_key" in checked:
                self.db.execute(
                    "INSERT INTO tally VALUES (?, ?, ?, ?)",
                    (f"{tally_id}#rule", checked["rule_key"], now, checked["on_ms"]),
                )
            if run is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO routine_targets VALUES (?, ?, ?)",
                    checked["routine_target"],
                )
                self.db.execute(
                    "INSERT INTO routine_charges VALUES (?, ?, ?)",
                    (tally_id, run.cmd, checked["on_ms"]),
                )
                # A signature consumes this step even if the reply to its write is lost.
                run.step += 1
                run.prior_until = deadline + checked["settling"]
                run.next_call_at = run.prior_until
                run.prior_write = (thing, cmd, challenge.boot)
                run.boots[thing] = challenge.boot
            self._signed[cmd] = (thing, challenge.admission(), tally_id)
        signed = (
            key,
            thing,
            challenge.boot,
            challenge.nonce,
            challenge.end,
            cmd,
            ref,
            challenge.rev,
        )
        tag = (
            ""
            if adapter
            else (renew_tag(*signed) if renewal else auth_tag(*signed, checked["args"]))
        )
        return {
            "adm": {"nonce": challenge.nonce, "end": challenge.end},
            "auth": tag,
            "rev": challenge.rev,
            "boot": challenge.boot,
            "on_ms": checked["on_ms"],
        }

    def _settle(self, cmd: str, refused: Mapping[str, Any] | None) -> dict[str, Any]:
        """Record a proven refusal while keeping its live admission reserved (DC-24, DC-26)."""
        signed = self._signed.pop(cmd, None)
        if signed is None or refused is None:
            return {"readmit": False}
        thing, admission, tally_id = signed
        if may_readmit(authority_key(self._secret(thing)), thing, admission, refused):
            # At the original revision, an expired write neither ran nor can still run.
            self._record_refusal(
                tally_id, unused=tally_id == cmd and refused["reason"] == "expired"
            )
            return {"readmit": True}
        return {"readmit": False}

    def _record_refusal(self, tally_id: str, *, unused: bool = False) -> None:
        with self._transaction():
            self.db.execute(
                "UPDATE admission_life SET refused = ? WHERE id = ?",
                (REFUSED_UNUSED if unused else 1, tally_id),
            )
            self._advance_admissions()

    def _retry(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Identify an identical command whose earlier attempt was proven refused."""
        cmd = str(message["cmd"])
        if message.get("renew"):
            row = self.db.execute(
                "SELECT a.id, a.deadline, a.request, a.refused "
                "FROM output_tally o JOIN admission_life a USING (id) "
                "WHERE o.cmd = ? AND o.renewal = 1 AND a.refused != 0 AND a.deadline IS NOT NULL "
                "ORDER BY a.seq DESC LIMIT 1",
                (cmd,),
            ).fetchone()
        else:
            row = self.db.execute(
                "SELECT a.id, a.deadline, a.request, "
                "a.refused AND (a.deadline IS NOT NULL OR o.id IS NULL) "
                "FROM admission_life a LEFT JOIN output_tally o USING (id) WHERE a.id = ?",
                (cmd,),
            ).fetchone()
        if row is None:
            return {}
        tally_id, deadline, request, proven = row
        if not proven or request != _command_request(message):
            return {"refused": refusal("command_conflict", "never", "authority", field="cmd")}
        return {"id": tally_id, "deadline": deadline}

    def _replace_admissions(self, target: str, challenge: Challenge, before: int) -> set[str]:
        """Retire only admissions signed before this authenticated challenge was requested."""
        replaced: set[str] = set()
        rows = self.db.execute(
            "SELECT a.id, a.nonce, a.rev, a.refused, o.boot, o.end, o.cmd "
            "FROM output_tally o JOIN admission_life a USING (id) "
            "WHERE o.target = ? AND o.renewal = 0 AND a.deadline IS NOT NULL AND a.seq <= ?",
            (target, before),
        ).fetchall()
        for tally_id, nonce, rev, refused, boot, end, cmd in rows:
            earlier = Admission(boot, nonce, end, cmd, challenge.ref, rev)
            # A renewal leaves rev unchanged, and a different boot can hide earlier spend.
            if nonce and boot == challenge.boot and challenge.replaces_unused(earlier):
                if refused:
                    self._refund(tally_id)
                self.db.execute(
                    "UPDATE admission_life SET deadline = NULL WHERE id = ?", (tally_id,)
                )
                replaced.add(tally_id)
        return replaced

    def _migrate_admissions(self) -> None:
        """Old wall-clock deadlines are replaced by a full conservative wait from startup."""
        for tally_id, target, duration in self.db.execute(
            "SELECT id, target, MAX(0, deadline - at) FROM output_tally"
        ):
            action = self._action(target)
            settling = 0 if action is None else action["nm:limits"]["settle_ms"]
            self.db.execute(
                "INSERT INTO admission_life "
                "(id, epoch, deadline, duration, settling, nonce, rev, request, refused) "
                "VALUES (?, '', 0, ?, ?, '', 0, '', 0)",
                (tally_id, duration, settling),
            )
        for table in ("grants", "approvals"):
            for record in self._all(table):
                if "revoked" in record:
                    self._track_revocation(table, record)
        self.db.execute("ALTER TABLE seen ADD COLUMN elapsed INTEGER")
        self.db.execute("ALTER TABLE seen ADD COLUMN epoch TEXT")
        self.db.execute("PRAGMA user_version = 1")

    def _advance_admissions(self) -> None:
        """Retire elapsed admissions, using a full wait if the elapsed-time epoch changed."""
        now = self.monotonic()
        self.db.execute(
            "UPDATE admission_life SET deadline = ? + duration, epoch = ? "
            "WHERE deadline IS NOT NULL AND epoch != ?",
            (now, _CLOCK_EPOCH, _CLOCK_EPOCH),
        )
        for (tally_id,) in self.db.execute(
            "SELECT a.id FROM admission_life a JOIN output_tally o USING (id) "
            "WHERE a.refused = ? AND a.deadline + a.settling < ?",
            (REFUSED_UNUSED, now),
        ).fetchall():
            self._refund(tally_id)
        self.db.execute(
            "UPDATE admission_life SET deadline = NULL WHERE deadline + settling < ?",
            (now,),
        )

    def _refund(self, tally_id: str) -> None:
        self.db.execute("DELETE FROM tally WHERE cmd IN (?, ?)", (tally_id, f"{tally_id}#rule"))
        self.db.execute("DELETE FROM output_tally WHERE id = ?", (tally_id,))
        self.db.execute("DELETE FROM routine_charges WHERE id = ?", (tally_id,))

    def _routine_source(self, thing: str) -> Session | None:
        """Use only a session held by this service for evidence used to gate writes."""
        adapter = self._adapters.get(thing)
        return adapter[0] if adapter is not None else None

    def _last_call(self, principal: str) -> int | None:
        row = self.db.execute(
            "SELECT elapsed, epoch FROM seen WHERE principal=?", (principal,)
        ).fetchone()
        return int(row[0]) if row is not None and row[1] == _CLOCK_EPOCH else None

    def _seen(self, principal: str) -> None:
        """Record a call; one after a silence past the idle time shuts that day's window (SP-24)."""
        now = self.clock()
        if not self._routine_call_live(principal):
            for run in list(self._routine_runs.values()):
                if run.principal == principal and run.rule is None:
                    self._routine_runs.pop(run.cmd, None)
        grant = self._grant(principal)
        for effect in grant["effects"] if grant else []:
            armed = effect.get("armed")
            if armed is None:
                continue
            key, start, until = self._armed_window(armed, now)
            if (
                start <= now <= until
                and self._call_age(principal, start, now) > armed["idle_close_s"] * 1000
            ):
                self.db.execute("INSERT OR IGNORE INTO shut VALUES (?)", (key,))
        self.db.execute(
            "INSERT OR REPLACE INTO seen (principal, at, elapsed, epoch) VALUES (?, ?, ?, ?)",
            (principal, now, self.monotonic(), _CLOCK_EPOCH),
        )

    def _call_fresh_ms(self) -> int:
        return CALL_FRESH_MS

    def _armed_window(self, armed: Mapping[str, Any], now: int) -> tuple[str, int, int]:
        return _window(armed, now)

    def _call_age(self, principal: str, start: int, now: int) -> int:
        row = self.db.execute(
            "SELECT at, elapsed, epoch FROM seen WHERE principal = ?", (principal,)
        ).fetchone()
        if row is None or row[0] < start:
            return now - start
        if row[2] != _CLOCK_EPOCH:
            return 2**63
        return self.monotonic() - int(row[1])

    def _secret(self, thing: str) -> bytes:
        row = self.db.execute("SELECT s FROM secrets WHERE thing = ?", (thing,)).fetchone()
        if row is None:
            raise KeyError(f"{thing} is not paired")
        return bytes.fromhex(row[0])


def _command_request(message: Mapping[str, Any]) -> str:
    """The command and its authority context, excluding per-attempt transport fields."""
    fields = {"op", "expect_boot", "expect_rev", "deadline_ms"}
    return digest(
        json.dumps({k: v for k, v in message.items() if k not in fields}, sort_keys=True).encode()
    )


def main() -> None:
    """Run the authority service or a local owner command."""
    from .authority_service import run

    run(Service)


if __name__ == "__main__":
    main()
