"""Authority tags and proofs: labelled lines joined by line feeds, tagged under one key."""

from .args import Args, canonical_args
from .keys import tag16


def _tag(key: bytes, *lines: str | int) -> str:
    return tag16(key, "\n".join(map(str, lines)).encode())


def pair_proof(link: bytes, thing: str, model: str, fw: str, manifest: str) -> str:
    """The node's proof, under the link key, that it holds `S` and is the model approved."""
    return _tag(link, "nm05 pair", thing, model, fw, manifest)


def challenge_proof(
    authority: bytes,
    thing: str,
    boot: str,
    an: str,
    nonce: str,
    rev: int,
    now: int,
    end: int,
    ref: str,
    cmd: str,
) -> str:
    """The node's proof of an admission's clock, deadline and revision."""
    return _tag(authority, "nm05 chal", thing, boot, an, nonce, rev, now, end, ref, cmd)


def auth_tag(
    authority: bytes,
    thing: str,
    boot: str,
    nonce: str,
    end: int,
    cmd: str,
    ref: str,
    rev: int,
    args: Args,
) -> str:
    """The authority service's tag on a live `write`."""
    return _tag(
        authority, "nm05 auth", thing, boot, nonce, end, cmd, ref, rev, canonical_args(args)
    )


def renew_tag(
    authority: bytes, thing: str, boot: str, nonce: str, end: int, cmd: str, ref: str, rev: int
) -> str:
    """The authority service's tag on a `renew`."""
    return _tag(authority, "nm05 renew", thing, boot, nonce, end, cmd, ref, rev)


def refusal_proof(
    authority: bytes,
    thing: str,
    boot: str,
    nonce: str,
    end: int,
    cmd: str,
    ref: str,
    rev: int,
    reason: str,
) -> str:
    """The node's proof that a refused live `write` started no effect."""
    return _tag(authority, "nm05 refuse", thing, boot, nonce, end, cmd, ref, rev, reason)
