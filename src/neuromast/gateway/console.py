"""The owner's console: a page on the loopback interface, served by the authority service.

Every approval needs WebAuthn user verification on a platform authenticator or security key
(SP-33). A browser session alone approves nothing, and no agent tool reaches this module.
"""

import hashlib
import hmac
import json
import secrets
import socket
import ssl
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

from ..contract.canonical import Json, canonical_json
from .authority import CLASSES, Service
from .authority_budget import window_days
from .authority_catalogue import DAY_TOTALS, WINDOW_TOTALS, tunable, unenforced
from .records import errors, record_digest
from .routines import producers as routine_producers
from .rules import passed_replay, requires_replay
from .times import DAY_MS, iso, parse_iso

CHALLENGE_MS = 120_000
RULE_DAYS = 30
REQUIRED = UserVerificationRequirement.REQUIRED


class Refused(Exception):
    """A console request that approves nothing."""


class ReplayRequired(Refused):
    """The owner needs a successful rehearsal before an approval can be offered."""


class Console:
    """Registration of the owner's authenticator, and approvals bound to a digest."""

    def __init__(
        self,
        service: Service,
        port: int,
        setup_code: str | None = None,
        *,
        confirm_presence: Callable[[str, str], None] | None = None,
    ) -> None:
        self.service = service
        self.confirm_presence = confirm_presence
        self.rp_id = "localhost"
        self.origin = f"https://localhost:{port}"
        self.setup_code = setup_code or secrets.token_hex(8)
        self._challenges: dict[str, tuple[bytes, int]] = {}
        service.db.execute(
            "CREATE TABLE IF NOT EXISTS credentials (id TEXT PRIMARY KEY, key BLOB, count INTEGER)"
        )

    def registration_options(self, code: str) -> dict[str, Any]:
        """Start registering an authenticator; the setup code is shown only to the owner."""
        self._code(code)
        options = generate_registration_options(
            rp_id=self.rp_id,
            rp_name="Neuromast console",
            user_name="owner",
            authenticator_selection=AuthenticatorSelectionCriteria(user_verification=REQUIRED),
        )
        self._challenges["register"] = (options.challenge, self.service.clock() + CHALLENGE_MS)
        return json.loads(options_to_json(options))

    def has_authenticator(self) -> bool:
        return self.service.db.execute("SELECT 1 FROM credentials LIMIT 1").fetchone() is not None

    def register(self, code: str, credential: dict[str, Any]) -> str:
        """Keep a verified authenticator's public key, and return its id."""
        self._code(code)
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=self._challenge("register"),
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                require_user_verification=True,
            )
        except InvalidRegistrationResponse as error:
            raise Refused(str(error)) from None
        name = bytes_to_base64url(verified.credential_id)
        self.service.db.execute(
            "INSERT OR REPLACE INTO credentials VALUES (?, ?, ?)",
            (name, verified.credential_public_key, verified.sign_count),
        )
        return name

    def approval_options(self, pending_id: str, reviewed: str | None = None) -> dict[str, Any]:
        """Start an approval; the challenge carries the pending record's digest."""
        pending = self._pending(pending_id)
        if reviewed is not None and reviewed != _review_digest(pending):
            raise Refused("the pending record changed; refresh the console")
        self.draft(pending)
        return self._verification_options(pending_id, pending)

    def _verification_options(self, purpose: str, pending: dict[str, Any]) -> dict[str, Any]:
        bound = bytes.fromhex(_review_digest(pending))[:16]
        challenge = secrets.token_bytes(16) + bound
        rows = self.service.db.execute("SELECT id FROM credentials").fetchall()
        allowed = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(r[0])) for r in rows]
        if not allowed:
            raise Refused("register an authenticator first")
        options = generate_authentication_options(
            rp_id=self.rp_id,
            challenge=challenge,
            allow_credentials=allowed,
            user_verification=REQUIRED,
        )
        now = self.service.clock()
        self._challenges = {key: value for key, value in self._challenges.items() if value[1] > now}
        if len(self._challenges) >= 128:
            self._challenges.pop(next(iter(self._challenges)))
        self._challenges[purpose] = (challenge, now + CHALLENGE_MS)
        return json.loads(options_to_json(options))

    def approve(self, pending_id: str, credential: dict[str, Any]) -> dict[str, Any]:
        """Verify the owner's gesture, then record the approval exactly as it was shown."""
        pending = self._pending(pending_id)
        challenge = self._verify(pending_id, pending, credential)
        if pending["kind"] == "presence":
            approval = {"presence": True}
        else:
            approval = self.draft(pending)
            if pending["kind"] == "artifact":
                approval["id"] += f"-{challenge[:8].hex()}"
        self.service.finish_review(pending, approval, self.confirm_presence)
        return approval

    def _verify(self, purpose: str, pending: dict[str, Any], credential: dict[str, Any]) -> bytes:
        row = self.service.db.execute(
            "SELECT key, count FROM credentials WHERE id = ?", (credential.get("id"),)
        ).fetchone()
        if row is None:
            raise Refused("unknown authenticator")
        challenge = self._challenge(purpose)
        expected = bytes.fromhex(_review_digest(pending))[:16]
        if not hmac.compare_digest(challenge[16:], expected):
            raise Refused("the pending record changed")
        try:
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                credential_public_key=row[0],
                credential_current_sign_count=row[1],
                require_user_verification=True,
            )
        except InvalidAuthenticationResponse as error:
            raise Refused(str(error)) from None
        self.service.db.execute(
            "UPDATE credentials SET count = ? WHERE id = ?",
            (verified.new_sign_count, credential["id"]),
        )
        return challenge

    def owner_options(self, action: dict[str, Any]) -> dict[str, Any]:
        """Bind a WebAuthn challenge to the exact owner action it will authorize."""
        operation = action.get("operation")
        if operation not in ("set_grant", "revoke_grant", "revoke_approval", "release", "settle"):
            raise Refused("unknown owner action")
        purpose = "owner:" + secrets.token_hex(16)
        return {"purpose": purpose, "options": self._verification_options(purpose, action)}

    def owner_action(
        self, purpose: str, action: dict[str, Any], credential: dict[str, Any]
    ) -> dict[str, Any]:
        """Apply one verified grant or reconciliation action."""
        if not purpose.startswith("owner:"):
            raise Refused("wrong challenge purpose")
        self._verify(purpose, action, credential)
        operation = action["operation"]
        if operation == "set_grant":
            grant = action["grant"]
            self.service.set_console_grant(grant)
            self.service.queue_windows()
            return {"grant": grant["id"], "revision": grant["revision"]}
        if operation == "revoke_grant":
            found = self.service.revoke("grants", action["id"])
            if found is None:
                raise Refused("unknown grant")
            return {"state": found}
        if operation == "revoke_approval":
            found = self.service.revoke("approvals", action["id"])
            if found is None:
                raise Refused("unknown approval")
            return {"state": found}
        if operation in ("release", "settle"):
            return self.service.reconcile_run(operation, action)
        raise Refused("unknown owner action")

    def draft(self, pending: dict[str, Any]) -> dict[str, Any]:
        """The approval a pending request becomes, with its worst case in plain words."""
        if pending["kind"] == "presence":
            label = f"Confirm supervision of {pending['target']} for {pending['principal']}"
            if pending.get("after_restart"):
                label += " after gateway recovery. Check the load, stop and controller first."
            return {"worst_case": label}
        record: dict[str, Any] = pending["record"]
        now = self.service.clock()
        suffix = hashlib.sha256(pending["id"].encode()).hexdigest()[:24]
        approval: dict[str, Any] = {
            "id": f"approval:{now}-{suffix}",
            "kind": pending["kind"],
            "subject": record["id"],
            "subject_digest": pending["subject_digest"],
            "principal": pending["principal"],
            "target": pending["target"],
            "scope": pending["scope"],
            "given": {"at": iso(now), "method": "webauthn"},
        }
        if pending["kind"] == "direct_window":
            armed = self._armed(record, pending["target"])
            current = self.service.console_grant(record["id"])
            if (
                current is None
                or "revoked" in current
                or record_digest(current) != record_digest(record)
            ):
                raise Refused("this window no longer belongs to a current grant")
            if pending["principal"] != current["principal"] or pending["scope"] != "act":
                raise Refused("this window does not match the grant's principal and scope")
            return (
                approval | self._window_terms(record, pending["target"]) | {"id": armed["approval"]}
            )
        if pending["kind"] == "artifact":
            evaluation = pending["evaluation"]
            words = (
                f"Install simulated {record['kind']} {record['digest']} on "
                f"{pending['target']} with outputs inhibited. "
                f"Offline evaluation report {evaluation['report']}."
            )
            if record["kind"] == "model":
                words += (
                    f" Simulated replay on {evaluation['dataset']} recorded "
                    f"{evaluation['misses']} misses and {evaluation['false_alarms']} false alarms."
                    " The model runs in shadow first."
                )
            return approval | {"expires": iso(now + RULE_DAYS * DAY_MS), "worst_case": words}
        if pending["kind"] == "routine":
            thing, _, ref = pending["target"].rpartition("/")
            described = self.service.thing(thing)
            site = described["actions"][ref]["nm:site"] if described else {"class": CLASSES[-1]}
            total = record["max_cost"].get("on_ms", 0)
            return approval | {
                "expires": iso(min(parse_iso(record["expires"]), now + RULE_DAYS * DAY_MS)),
                "producers": routine_producers(record),
                "class": site["class"],
                "max_starts_per_day": 1,
                "max_total": {"on_ms_per_day": total},
                "worst_case": (
                    f"One run per day, up to {total} ms on-time "
                    f"and {record['max_run_ms']} ms elapsed"
                ),
            }
        producers = [_producer(i, i["ref"]) for i in record["inputs"]]
        expires = min(parse_iso(record["expires"]), now + RULE_DAYS * DAY_MS)
        approval |= {"producers": producers, "expires": iso(expires)}
        if pending["scope"] == "watch":
            tell = record["effect"]["tell"]
            words = f"a {tell['level']} note to {tell.get('route', 'no route')}"
            return approval | {"evidence": tell["evidence"], "worst_case": words}
        then = record["effect"]["then"]
        thing, _, ref = then["target"].rpartition("/")
        described = self.service.thing(thing)
        site = described["actions"][ref]["nm:site"] if described else {"class": CLASSES[-1]}
        if (name := unenforced(then["max_total"], DAY_TOTALS)) is not None:
            raise Refused(f"max_total {name} has no period the authority enforces")
        total = ", ".join(f"{n} {v}" for n, v in then["max_total"].items())
        approval |= {
            "class": site["class"],
            "max_starts_per_day": then["max_starts_per_day"],
            "max_total": then["max_total"],
            "worst_case": f"at most {then['max_starts_per_day']} starts a day; {total}",
        }
        action = described["actions"].get(ref) if described else None
        if requires_replay(record, action) and not passed_replay(pending):
            raise ReplayRequired(
                f"Run nm_routine test for {record['id']} with measured history. "
                "A successful replay with outputs inhibited is required before approval."
            )
        # SP-21: ranges only for a benign, self-ending effect, by the installed output.
        if "tunable" in record and action is not None and tunable(action):
            approval["tunable"] = record["tunable"]
        return approval

    def label(self, pending: dict[str, Any]) -> str:
        """The button's words: it names its action."""
        if pending["kind"] == "direct_window":
            armed = self._armed(pending["record"], pending["target"])
            minutes = (parse_iso(armed["until"]) - parse_iso(armed["from"])) // 60_000
            return f"Approve {minutes}-minute window"
        if pending["kind"] == "presence":
            return "Confirm supervision"
        return f"Approve {pending['scope']} {pending['kind']} {pending['record']['id']}"

    def page(self) -> str:
        """The console page: what waits, its worst case, and one button each."""
        items: list[str] = []
        for pending in self.service.pending():
            try:
                self._pending(pending["id"])
                approval = self.draft(pending)
                details = {**pending.get("record", {}), **approval}
                if pending["kind"] in ("routine", "rule"):
                    details["replay"] = pending.get("replay", "No replay attached")
                reviewed = _review_digest(pending)
                items.append(
                    f"<li><p>{_escape(approval['worst_case'])}</p>"
                    "<details><summary>Approval details</summary>"
                    f"<pre>{_pretty(details)}</pre></details>"
                    f"<button data-pending='{_escape(pending['id'])}' data-reviewed='{reviewed}'>"
                    f"{_escape(self.label(pending))}</button></li>"
                )
            except ReplayRequired as error:
                items.append(f"<li>{_escape(str(error))}</li>")
            except (Refused, KeyError, ValueError, TypeError, StopIteration):
                continue
        revocations = "".join(
            f"<li>{_escape(r['id'])} — {r['state']}</li>" for r in self.service.revocations()
        )
        page = _PAGE.replace(
            "<!--items-->", "".join(items) or "<li>Nothing waits for approval.</li>"
        )
        page = page.replace(
            "<!--revocations-->",
            f"<h2>Revocations</h2><ul>{revocations}</ul>" if revocations else "",
        )
        page = page.replace("<!--approvals-->", _pretty(self.service.console_approvals()))
        return page.replace("<!--records-->", _pretty(self.service.console_records())).replace(
            "<!--limits-->", _pretty(self.service.installed_limits())
        )

    def _window_terms(self, grant: dict[str, Any], target: str) -> dict[str, Any]:
        armed = self._armed(grant, target)
        start, end = parse_iso(armed["from"]), parse_iso(armed["until"])
        days = window_days(armed, start)
        if not 0 < end - start <= DAY_MS or not 1 <= days <= RULE_DAYS:
            raise Refused("a window needs a valid day and series length")
        expires = min(parse_iso(grant["expires"]), end + (days - 1) * DAY_MS)
        if expires <= max(self.service.clock(), start):
            raise Refused("this window has expired")
        if (name := unenforced(armed["max_total"], WINDOW_TOTALS)) is not None:
            raise Refused(f"max_total {name} has no period the authority enforces")
        total = ", ".join(f"{n} {v}" for n, v in armed["max_total"].items())
        words = f"At most {armed['max_starts']} starts each day, {total}. Ends {iso(expires)}."
        if days > 1:
            across_days = ", ".join(f"{n * days} {v}" for n, v in armed["max_total"].items())
            words += (
                f" Across the series: up to {armed['max_starts'] * days} starts, {across_days}."
            )
        return {
            "class": "benign",
            "worst_case": words,
            "expires": iso(expires),
        }

    def _armed(self, grant: dict[str, Any], target: str) -> dict[str, Any]:
        effect = next(e for e in grant["effects"] if e["target"] == target)
        return effect["armed"]

    def _code(self, code: str) -> None:
        if self.has_authenticator():
            raise Refused("the owner authenticator is already registered")
        if not hmac.compare_digest(code.encode(), self.setup_code.encode()):
            raise Refused("wrong setup code")

    def _challenge(self, purpose: str) -> bytes:
        challenge, until = self._challenges.pop(purpose, (b"", 0))
        if not challenge or self.service.clock() > until:
            raise Refused("no live challenge")
        return challenge

    def _pending(self, pending_id: str) -> dict[str, Any]:
        found = next((p for p in self.service.pending() if p["id"] == pending_id), None)
        if found is None or (
            not self.service.current_prompt(found)
            if found["kind"] == "presence"
            else errors(found["record"], _SCHEMAS[found["kind"]])
        ):
            raise Refused("nothing valid waits under that id")
        return found


_SCHEMAS = {
    "rule": "rule.schema.json",
    "routine": "routine.schema.json",
    "artifact": "artifact.schema.json",
    "direct_window": "grant.schema.json",
}


def serve(console: Console, port: int, tls: ssl.SSLContext | None = None) -> ThreadingHTTPServer:
    """Serve only owner-authenticated HTTPS connections on loopback."""
    if tls is None or tls.verify_mode != ssl.CERT_REQUIRED:
        raise ValueError("the owner console requires mutual TLS")
    context = tls
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_GET(self) -> None:
            if not self._local():
                return
            if self.path == "/":
                with console.service.lock:
                    body = console.page().encode()
                self._send(200, body, "text/html; charset=utf-8")
            else:
                self._send(404, b"{}", "application/json")

        def do_POST(self) -> None:
            if not self._local():
                return
            if self.headers.get("Origin") != console.origin:
                self._send(403, b'{"error":"origin"}', "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024 * 1024:
                    raise Refused("invalid request length")
                raw: object = json.loads(self.rfile.read(length))
                if not isinstance(raw, dict):
                    raise Refused("the request must be a JSON object")
                asked = cast(dict[str, Any], raw)
                with console.service.lock:
                    answer = _route(console, self.path, asked)
            except (Refused, KeyError, TypeError, ValueError, OSError, StopIteration) as error:
                self._send(400, json.dumps({"error": str(error)}).encode(), "application/json")
                return
            self._send(200, json.dumps(answer).encode(), "application/json")

        def _local(self) -> bool:
            if self.client_address[0] != "127.0.0.1" or self.headers.get("Host") not in hosts:
                self._send(403, b'{"error":"host"}', "application/json")
                return False
            return True

        def _send(self, status: int, body: bytes, media: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    class OwnerServer(ThreadingHTTPServer):
        def process_request_thread(self, request: Any, client_address: Any) -> None:
            connection = cast(socket.socket, request)
            # Handshake on each worker, with a deadline, before parsing any HTTP request.
            connection.settimeout(Handler.timeout)
            try:
                authenticated = context.wrap_socket(connection, server_side=True)
            except OSError:
                self.shutdown_request(connection)
                return
            super().process_request_thread(authenticated, client_address)

    server = OwnerServer(("127.0.0.1", port), Handler)
    server.daemon_threads = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _route(console: Console, path: str, asked: dict[str, Any]) -> object:
    if path == "/register/options":
        return console.registration_options(asked["code"])
    if path == "/register":
        return {"credential": console.register(asked["code"], asked["credential"])}
    if path == "/approve/options":
        return console.approval_options(asked["pending"], asked.get("reviewed"))
    if path == "/approve":
        return console.approve(asked["pending"], asked["credential"])
    if path == "/owner/options":
        return console.owner_options(asked["action"])
    if path == "/owner":
        return console.owner_action(asked["purpose"], asked["action"], asked["credential"])
    raise KeyError(path)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&#39;")
    )


def _pretty(record: object) -> str:
    return _escape(json.dumps(record, ensure_ascii=False, indent=2))


def _review_digest(pending: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(cast(Json, pending))).hexdigest()


def _producer(record: dict[str, Any], ref: str) -> dict[str, str]:
    return {"ref": ref, "producer": record["producer"]} | {
        name: record[name] for name in ("cal", "source") if name in record
    }


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Neuromast console</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font:16px system-ui;margin:2rem;max-width:40rem}
button{font:inherit;padding:.5rem 1rem}
textarea{display:block;width:100%;min-height:7rem}
pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
</head><body>
<h1>Neuromast console</h1>
<p>Confirm changes with your fingerprint, face or security key.</p>
<ul id="items"><!--items--></ul>
<!--revocations-->
<details><summary>Grants</summary><pre><!--records--></pre>
<label>Grant JSON<textarea id="grant"></textarea></label>
<button data-owner="set_grant">Set grant</button>
<p><label>Grant id <input id="grant-id"></label>
<button data-owner="revoke_grant">Revoke grant</button></p></details>
<details><summary>Approvals</summary><pre><!--approvals--></pre>
<p><label>Approval id <input id="approval-id"></label>
<button data-owner="revoke_approval">Revoke approval</button></p></details>
<details><summary>Reconcile a fenced instrument run</summary>
<p><label>Output target <input id="target"></label> <label>Command id <input id="cmd"></label></p>
<p><button data-owner="release">Release fence after a native status check</button></p>
<label>Complete native start list (optional for client-reference lookup)
<textarea id="starts"></textarea></label>
<p><button data-owner="settle">Settle command from native evidence</button></p></details>
<details><summary>Installed device limits</summary><pre><!--limits--></pre></details>
<details><summary>Register an authenticator</summary>
<p><input id="code" placeholder="setup code">
<button id="register">Register this authenticator</button></p>
</details>
<p id="status" role="status"></p>
<script>
const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)))
  .replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")),
  c => c.charCodeAt(0));
const post = async (path, body) => {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)});
  const answer = await r.json();
  if (!r.ok) throw new Error(answer.error);
  return answer;
};
const say = (text) => { document.getElementById("status").textContent = text; };
document.getElementById("register").onclick = async () => {
  try {
    const code = document.getElementById("code").value;
    const o = await post("/register/options", {code});
    o.challenge = unb64(o.challenge); o.user.id = unb64(o.user.id);
    (o.excludeCredentials || []).forEach(c => c.id = unb64(c.id));
    const c = await navigator.credentials.create({publicKey: o});
    await post("/register", {code, credential: {id: c.id, rawId: b64(c.rawId), type: c.type,
      response: {clientDataJSON: b64(c.response.clientDataJSON),
                 attestationObject: b64(c.response.attestationObject)}}});
    say("Authenticator registered.");
  } catch (e) { say("Not registered: " + e.message); }
};
const assertion = async (o) => {
  o.challenge = unb64(o.challenge);
  (o.allowCredentials || []).forEach(c => c.id = unb64(c.id));
  const c = await navigator.credentials.get({publicKey: o});
  return {id: c.id, rawId: b64(c.rawId), type: c.type,
    response: {clientDataJSON: b64(c.response.clientDataJSON),
               authenticatorData: b64(c.response.authenticatorData),
               signature: b64(c.response.signature),
               userHandle: c.response.userHandle ? b64(c.response.userHandle) : null}};
};
document.querySelectorAll("button[data-pending]").forEach(button => button.onclick = async () => {
  try {
    const pending = button.dataset.pending;
    const reviewed = button.dataset.reviewed;
    const credential = await assertion(await post("/approve/options", {pending, reviewed}));
    await post("/approve", {pending, credential});
    say("Approved."); location.reload();
  } catch (e) { say("Not approved: " + e.message); }
});
const value = (id) => document.getElementById(id).value.trim();
document.querySelectorAll("button[data-owner]").forEach(button => button.onclick = async () => {
  try {
    const operation = button.dataset.owner;
    const action = {operation};
    if (operation === "set_grant") action.grant = JSON.parse(value("grant"));
    else if (operation === "revoke_grant") action.id = value("grant-id");
    else if (operation === "revoke_approval") action.id = value("approval-id");
    else {
      action.target = value("target"); action.cmd = value("cmd");
      if (operation === "settle" && value("starts")) action.starts = JSON.parse(value("starts"));
    }
    const {purpose, options} = await post("/owner/options", {action});
    const answer = await post("/owner", {purpose, action, credential: await assertion(options)});
    say(JSON.stringify(answer));
  } catch (e) { say(e.message); }
});
</script>
</body></html>
"""
