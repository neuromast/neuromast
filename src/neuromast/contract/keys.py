"""The key schedule: HKDF-SHA-256 from the secret `S` to link, authority and session keys."""

import hashlib
import hmac
from dataclasses import dataclass

_ZERO_SALT = bytes(32)


def hkdf(ikm: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    """Derive `length` bytes by HKDF-SHA-256 (RFC 5869)."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm = block = b""
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([len(okm) // 32 + 1]), hashlib.sha256).digest()
        okm += block
    return okm[:length]


def tag16(key: bytes, message: bytes) -> str:
    """Return the first 16 bytes of HMAC-SHA-256 in lower-case hex."""
    return hmac.new(key, message, hashlib.sha256).digest()[:16].hex()


def same_tag(a: str, b: str) -> bool:
    """Compare two tags in constant time."""
    return hmac.compare_digest(a.encode(), b.encode())


def link_key(secret: bytes) -> bytes:
    """Derive the link key, which tags frames."""
    return hkdf(secret, _ZERO_SALT, b"nm05 link")


def authority_key(secret: bytes) -> bytes:
    """Derive the authority key, which tags admissions and proofs."""
    return hkdf(secret, _ZERO_SALT, b"nm05 auth")


def thing_id(secret: bytes) -> str:
    """Derive the instance id, `urn:nm:thing:` and 16 hex characters."""
    return "urn:nm:thing:" + hkdf(secret, _ZERO_SALT, b"nm05 id", 8).hex()


@dataclass(frozen=True)
class SessionKeys:
    """The two directional keys of one session."""

    g2d: bytes
    d2g: bytes


def session_keys(link: bytes, ng: str, nd: str) -> SessionKeys:
    """Derive a session's keys from the link key and the two hello nonces, given in hex."""
    salt = bytes.fromhex(ng) + bytes.fromhex(nd)
    return SessionKeys(hkdf(link, salt, b"nm05 g2d"), hkdf(link, salt, b"nm05 d2g"))
