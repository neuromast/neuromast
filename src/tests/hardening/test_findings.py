"""Strict regressions for simulated failures discovered outside the property suite."""

from pathlib import Path

from cryptography import x509

from neuromast.gateway.times import parse_iso
from tests.gateway.rig import AGENT, LAMP, SOIL, Rig
from tests.gateway.test_console import console_tls


def test_console_tls_fixtures_include_issuer_and_subject_key_ids(tmp_path: Path) -> None:
    console_tls(tmp_path)
    for issuer, leaf in (("server-ca", "localhost"), ("owner-ca", "owner")):
        ca = x509.load_pem_x509_certificate((tmp_path / f"{issuer}.pem").read_bytes())
        child = x509.load_pem_x509_certificate((tmp_path / f"{leaf}.pem").read_bytes())
        subject_id = ca.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
        authority_id = child.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier).value
        assert authority_id.key_identifier == subject_id.digest


def test_lost_stop_receipt_records_why_confirmation_is_unknown(tmp_path: Path) -> None:
    rig = Rig(tmp_path, own_account=False)
    try:
        cmd = "stop-reason"
        rig.cable.lose = {"stop"}
        response = rig.gateway.request(AGENT, {"action": "stop", "scope": LAMP, "cmd": cmd})
        assert response["state"] == "unknown" and "basis" not in response
        entry = rig.journal.last("receipt", cmd)
        assert entry is not None
        assert entry.body["outcome"] == {"state": "unknown", "reason": "reply_missing"}
    finally:
        Rig.open.remove(rig)
        rig.close()


def test_fact_is_no_longer_fresh_at_its_valid_until(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    try:
        rig.gateway.tick()
        fact = rig.gateway.state.latest(SOIL)
        if fact is None or "valid_until" not in fact:
            raise RuntimeError("no measured soil fact with a freshness deadline")
        cutoff = parse_iso(fact["valid_until"])
        states: list[str] = []
        for at in (cutoff - 1, cutoff, cutoff + 1):
            rig.wall.ms = at
            reading = rig.gateway.state.latest(SOIL)
            if reading is None:
                raise RuntimeError("the soil fact disappeared from the read projection")
            states.append(reading["state"])
        assert states == ["fresh", "stale", "stale"]
    finally:
        Rig.open.remove(rig)
        rig.close()
