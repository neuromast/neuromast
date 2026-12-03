"""The console: loopback only, and every approval needs a verified WebAuthn gesture."""

import hashlib
import http.client
import json
import os
import socket
import ssl
import struct
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import cbor2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from neuromast.adapters.instrument import Instrument, Journal, NativeRecord, NativeStart
from neuromast.adapters.simulators import SPECTRO, SimController, installation
from neuromast.contract.canonical import canonical_json
from neuromast.gateway.console import (
    Console,
    Refused,
    _route,  # pyright: ignore[reportPrivateUsage]
    serve,
)
from neuromast.gateway.driver_host import StdioPort, StdioSession
from neuromast.gateway.executor import Refused as Fenced
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors, record_digest

from .rig import AGENT, LAMP, Rig, record

RP = hashlib.sha256(b"localhost").digest()
UP, UV, AT = 0x01, 0x04, 0x40


class Authenticator:
    """A software authenticator for tests: a P-256 key, with user verification on demand."""

    def __init__(self, origin: str) -> None:
        self.origin = origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(16)
        self.count = 0

    def create(self, options: dict[str, Any]) -> dict[str, Any]:
        numbers = self.key.public_key().public_numbers()
        cose = {
            1: 2,
            3: -7,
            -1: 1,
            -2: numbers.x.to_bytes(32, "big"),
            -3: numbers.y.to_bytes(32, "big"),
        }
        attested = bytes(16) + struct.pack(">H", len(self.id)) + self.id + cbor2.dumps(cose)
        data = RP + bytes([UP | UV | AT]) + struct.pack(">I", 0) + attested
        client = self._client("webauthn.create", options)
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})
        response = {"clientDataJSON": _b64(client), "attestationObject": _b64(attestation)}
        return self._credential(response)

    def get(self, options: dict[str, Any], verified: bool = True) -> dict[str, Any]:
        self.count += 1
        data = RP + bytes([UP | (UV if verified else 0)]) + struct.pack(">I", self.count)
        client = self._client("webauthn.get", options)
        signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        response = {
            "clientDataJSON": _b64(client),
            "authenticatorData": _b64(data),
            "signature": _b64(signature),
        }
        return self._credential(response)

    def _client(self, kind: str, options: dict[str, Any]) -> bytes:
        body = {
            "type": kind,
            "challenge": options["challenge"],
            "origin": self.origin,
            "crossOrigin": False,
        }
        return json.dumps(body).encode()

    def _credential(self, response: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": _b64(self.id),
            "rawId": _b64(self.id),
            "type": "public-key",
            "response": response,
        }


def _b64(data: bytes) -> str:
    return bytes_to_base64url(data)


def ready(tmp_path: Path) -> tuple[Rig, Console, Authenticator, str]:
    """A console with the owner's authenticator registered and one acting rule waiting."""
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765, setup_code="code-1")
    owner = Authenticator(console.origin)
    console.register("code-1", owner.create(console.registration_options("code-1")))
    rule = record("rule-acting.json")
    pending = rig.authority.ask("rule", "act", AGENT, LAMP, rule)
    return rig, console, owner, pending


def test_registering_an_authenticator_needs_the_setup_code(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765, setup_code="code-1")
    with pytest.raises(Refused):
        console.registration_options("guess")


def test_an_approval_binds_the_digest_target_scope_and_expiry(tmp_path: Path) -> None:
    rig, console, owner, pending = ready(tmp_path)
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    assert errors(approval, "approval.schema.json") == []
    assert approval["subject_digest"] == record_digest(record("rule-acting.json"))
    assert (approval["target"], approval["scope"], approval["kind"]) == (LAMP, "act", "rule")
    assert (
        approval["given"]["method"] == "webauthn" and approval["expires"] <= "2026-12-22T19:00:01Z"
    )
    assert approval["worst_case"] == "at most 20 starts a day; on_ms_per_day 5000"
    assert rig.service.pending() == [] and approval in rig.authority.approvals()


def test_a_gesture_without_user_verification_approves_nothing(tmp_path: Path) -> None:
    rig, console, owner, pending = ready(tmp_path)
    with pytest.raises(Refused):
        console.approve(pending, owner.get(console.approval_options(pending), verified=False))
    assert len(rig.service.pending()) == 1


def test_a_browser_session_alone_approves_nothing(tmp_path: Path) -> None:
    rig, console, owner, pending = ready(tmp_path)
    options = console.approval_options(pending)
    stranger = Authenticator(console.origin)
    stranger.id = owner.id
    with pytest.raises(Refused):
        console.approve(pending, stranger.get(options))
    with pytest.raises(Refused):
        console.approve(pending, owner.get(options))  # the challenge was spent by the failure
    assert len(rig.service.pending()) == 1


def test_the_challenge_carries_the_pending_records_digest(tmp_path: Path) -> None:
    rig, console, _, pending = ready(tmp_path)
    challenge = base64url_to_bytes(console.approval_options(pending)["challenge"])
    (waiting,) = rig.service.pending()
    assert challenge[16:] == hashlib.sha256(canonical_json(waiting)).digest()[:16]


def test_a_window_button_names_its_action(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console = Console(rig.service, 8765)
    rig.authority.ask("direct_window", "act", AGENT, LAMP, record("grant.json"))
    (waiting,) = rig.service.pending()
    assert console.label(waiting) == "Approve 15-minute window"
    assert "Approve 15-minute window" in console.page()
    assert console.draft(waiting)["expires"] == "2026-11-22T19:15:00Z"


def test_console_approves_a_recomputed_routine_digest(tmp_path: Path) -> None:
    rig, console, owner, _ = ready(tmp_path)
    routine = record("routine.json")
    pending = rig.authority.ask(
        "routine", "act", AGENT, LAMP, routine, replay={"outputs_inhibited": True}
    )
    assert "outputs_inhibited" in console.page()
    approval = console.approve(pending, owner.get(console.approval_options(pending)))
    assert approval["subject_digest"] == record_digest(routine)
    assert approval["kind"] == "routine" and approval["target"] == LAMP

    assert errors(approval, "approval.schema.json") == []


def test_artifact_metadata_cannot_queue_an_approval_on_either_boundary(tmp_path: Path) -> None:
    rig, console, _, _ = ready(tmp_path)
    record_only = record("artifact-routine.json")
    before = rig.service.pending()
    with pytest.raises((KeyError, Refused, ValueError)):
        _route(console, "/artifact/pending", {"principal": AGENT, "record": record_only})
    with pytest.raises(ValueError, match="artifact"):
        rig.service.handle(
            {
                "op": "ask",
                "kind": "artifact",
                "scope": "build",
                "principal": AGENT,
                "target": record_only["target"],
                "record": record_only,
            }
        )
    assert rig.service.pending() == before

    pending_id = "pending:legacy-artifact"
    pending = {
        "id": pending_id,
        "kind": "artifact",
        "scope": "build",
        "principal": AGENT,
        "record": record_only,
        "target": record_only["target"],
        "subject_digest": record_only["digest"],
        "expires": "2026-11-23T00:00:00Z",
    }
    rig.service.db.execute("INSERT INTO pending VALUES (?, ?)", (pending_id, json.dumps(pending)))
    assert record_only["digest"] not in console.page()
    with pytest.raises(Refused, match="nothing valid waits"):
        console.approval_options(pending_id)


def _owner_action(console: Console, owner: Authenticator, **action: Any) -> dict[str, Any]:
    prepared = console.owner_options(action)
    return console.owner_action(prepared["purpose"], action, owner.get(prepared["options"]))


def test_grant_changes_require_a_gesture_and_previous_revocation(tmp_path: Path) -> None:
    rig, console, owner, _ = ready(tmp_path)
    grant = record("grant.json")
    next_grant = grant | {"revision": grant["revision"] + 1, "purpose": "Observe"}
    next_grant["digest"] = record_digest(next_grant)
    change = {"operation": "set_grant", "grant": next_grant}
    prepared = console.owner_options(change)
    with pytest.raises(Refused, match="changed"):
        console.owner_action(
            prepared["purpose"], {**change, "grant": grant}, owner.get(prepared["options"])
        )
    with pytest.raises(ValueError, match="revoke the previous grant"):
        _owner_action(console, owner, **change)
    assert _owner_action(console, owner, operation="revoke_grant", id=grant["id"]) == {
        "state": "complete"
    }
    assert rig.gateway.grant(AGENT) is None
    assert "complete" in console.page()
    assert _owner_action(console, owner, **change)["revision"] == next_grant["revision"]
    updated = rig.gateway.grant(AGENT)
    assert updated is not None and updated["purpose"] == "Observe"
    assert rig.service.handle({"op": "revoke_grant", "id": grant["id"]}).get("error")


def test_console_displays_the_installed_output_limits(tmp_path: Path) -> None:
    rig, console, _, _ = ready(tmp_path)
    thing, _, ref = LAMP.rpartition("/")
    installed = rig.service.thing(thing)
    assert installed is not None
    sheet = rig.service.installed_limits()[thing][ref]
    assert sheet["limits"] == installed["actions"][ref]["nm:limits"]
    assert sheet["safe"] == "off" and sheet["stop"] == "lamp"
    assert "Installed device limits" in console.page() and "max_on_ms" in console.page()


@pytest.mark.parametrize("ambiguous", [False, True])
@pytest.mark.parametrize("first", ["settle", "release"])
def test_console_reconciles_an_instrument_over_its_private_pipe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ambiguous: bool,
    first: str,
) -> None:
    from ..adapters.test_runtime import params

    rig, console, owner, _ = ready(tmp_path)
    installed = installation(SPECTRO)
    target = f"{installed.config.thing}/acquire"
    rig.service.put_thing(installed.installed)
    native = SimController(SPECTRO)
    path = tmp_path / "instrument.db"
    journal = Journal(path)
    try:
        node = Instrument(installed, native, journal, wall_ms=lambda: 100)

        class Pipe:
            reply = b""

            def write(self, data: bytes) -> None:
                self.reply += b"".join(node.exchange(data))

            def read(self) -> bytes:
                reply, self.reply = self.reply, b""
                return reply

        def attach() -> None:
            session = StdioSession(Pipe())
            session.hello(installed.config.thing)
            monkeypatch.setattr(
                rig.service,
                "_adapters",
                {installed.config.thing: (session, Mock(spec=StdioPort), True)},
            )
            rig.drivers.attach(
                installed.installed, rig.authority.adapter(installed.config.thing), True
            )

        attach()
        assert (
            node.dispatch("write", params(node, "lost", {"op": "start", "program": "tile"})) is None
        )
        answer = rig.service.handle(
            {
                "op": "adapter_relay",
                "thing": installed.config.thing,
                "method": "owner.release",
                "params": {"ref": "acquire", "cmd": "lost"},
            }
        )
        assert "error" in answer and journal.fenced("acquire")
        action = installed.actions["acquire"]
        dispatched = rig.journal.append(
            "command",
            {"target": target, "reservation": {"budget_key": action["nm:site"]["budget_key"]}},
            key="lost",
        )

        found = NativeStart(100, "tile", NativeRecord("completed", {"run": "R-0931"}, "R-0931"))
        starts = [asdict(found)]
        if ambiguous:
            starts += [asdict(NativeStart(100, "tile", NativeRecord("completed", {}, "panel")))]

        def settle() -> None:
            outcome = _owner_action(
                console, owner, operation="settle", target=target, cmd="lost", starts=starts
            )
            assert outcome["settled"] is not ambiguous

        def release() -> None:
            native.state = "unknown"
            with pytest.raises(ValueError, match="status"):
                _owner_action(console, owner, operation="release", target=target, cmd="lost")
            native.state = "idle"
            assert _owner_action(
                console, owner, operation="release", target=target, cmd="lost"
            ) == {
                "released": True,
                "native_state": "idle",
            }

        def check_view(*, released: bool, settled: bool) -> None:
            assert journal.fenced("acquire") is not released
            view = rig.gateway.executor.command("lost")
            assert view is not None
            if settled:
                assert (view["state"], view["basis"]) == ("completed", "native")
            else:
                assert view["state"] == "unknown" and "basis" not in view
            fence = rig.gateway.executor._fence  # pyright: ignore[reportPrivateUsage]
            if released:
                fence(action)
            else:
                with pytest.raises(Fenced, match="fenced"):
                    fence(action)

        if first == "settle":
            settle()
            check_view(released=False, settled=not ambiguous)
        else:
            release()
            check_view(released=True, settled=False)

        journal.db.close()
        journal = Journal(path)
        node = Instrument(installed, native, journal, wall_ms=lambda: 100)
        attach()
        rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
        check_view(released=first == "release", settled=first == "settle" and not ambiguous)

        if first == "settle":
            release()
        else:
            settle()
        check_view(released=True, settled=not ambiguous)
        evidence = rig.authority.reconciliation(target, "lost")
        assert evidence["released"] and evidence["outcome"]["state"] == (
            "unknown" if ambiguous else "completed"
        )
        if not ambiguous:
            recorded = rig.journal.last("outcome", "lost")
            assert recorded is not None and recorded.body["dispatch_rev"] == dispatched.rev
            assert recorded.body["outcome"] == {
                "cmd": "lost",
                "state": "completed",
                "basis": "native",
                "native": {"run": "R-0931"},
            }
        if ambiguous:
            still_unknown = _owner_action(
                console,
                owner,
                operation="settle",
                target=target,
                cmd="lost",
                starts=[asdict(found)],
            )
            assert not still_unknown["settled"] and journal.job("lost", "acquire") is None
    finally:
        journal.db.close()


def test_the_console_answers_only_on_loopback_and_from_its_own_origin(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 0))
        except PermissionError:
            pytest.skip("sandbox denies loopback binds")
        port = probe.getsockname()[1]
    console = Console(rig.service, port)
    with pytest.raises(ValueError, match="TLS"):
        serve(console, port)


def console_tls(directory: Path) -> tuple[ssl.SSLContext, ssl.SSLContext, ssl.SSLContext]:
    """Issue scripted TLS credentials in a private test directory."""
    now = datetime.now(UTC)

    def issue(
        name: str,
        *,
        issuer: x509.Certificate | None = None,
        signer: ec.EllipticCurvePrivateKey | None = None,
    ) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer.subject if issuer else subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(
                x509.BasicConstraints(ca=issuer is None, path_length=None), critical=True
            )
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key((signer or key).public_key()),
                critical=False,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=issuer is not None,
                    key_cert_sign=issuer is None,
                    crl_sign=issuer is None,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
        )
        if name == "localhost":
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False
            ).add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
        elif issuer is not None:
            builder = builder.add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
            )
        cert = builder.sign(signer or key, hashes.SHA256())
        (directory / f"{name}.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        if issuer is not None:
            path = directory / f"{name}.key"
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(
                    key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                )
        return cert, key

    server_ca, server_signer = issue("server-ca")
    owner_ca, owner_signer = issue("owner-ca")
    issue("localhost", issuer=server_ca, signer=server_signer)
    issue("owner", issuer=owner_ca, signer=owner_signer)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_verify_locations(cafile=str(directory / "owner-ca.pem"))
    server.load_cert_chain(directory / "localhost.pem", directory / "localhost.key")
    server.verify_mode = ssl.CERT_REQUIRED
    no_identity = ssl.create_default_context(cafile=str(directory / "server-ca.pem"))
    owner = ssl.create_default_context(cafile=str(directory / "server-ca.pem"))
    owner.load_cert_chain(directory / "owner.pem", directory / "owner.key")
    return server, owner, no_identity


def test_plain_loopback_cannot_read_console_records(tmp_path: Path) -> None:
    rig, _, _, _ = ready(tmp_path)
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 0))
        except PermissionError:
            pytest.skip("sandbox denies loopback binds")
        port = probe.getsockname()[1]
    console = Console(rig.service, port)
    server_tls, owner_tls, no_identity = console_tls(tmp_path)
    server = serve(console, port, server_tls)
    try:
        assert server.server_address[0] == "127.0.0.1"
        host = {"Host": f"localhost:{port}"}
        no_identity.maximum_version = ssl.TLSVersion.TLSv1_2
        with pytest.raises(ssl.SSLError, match="SSLV3_ALERT_HANDSHAKE_FAILURE"):
            _status(port, "GET", "/", host, no_identity)
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as plain:
            plain.request("GET", "/", headers=host)
            with pytest.raises((OSError, http.client.RemoteDisconnected)):
                plain.getresponse()
        assert _status(port, "GET", "/", host, owner_tls) == 200
        assert _status(port, "GET", "/", {"Host": "neuromast.example"}, owner_tls) == 403
        assert _status(port, "POST", "/approve", host, owner_tls) == 403
        origin = host | {"Origin": console.origin}
        assert _status(port, "POST", "/approve", origin, owner_tls, b'{"pending": "x"}') == 400
    finally:
        server.shutdown()
        server.server_close()


def _status(
    port: int,
    method: str,
    path: str,
    headers: dict[str, str],
    tls: ssl.SSLContext,
    body: bytes = b"",
) -> int:
    with closing(
        http.client.HTTPSConnection("localhost", port, timeout=5, context=tls)
    ) as connection:
        connection.request(method, path, body=body, headers=headers)
        return connection.getresponse().status
