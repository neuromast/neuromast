"""What the authority service may conclude from a driver host's word (DC-24, DC-26, DC-30)."""

from collections.abc import Mapping
from dataclasses import dataclass

from .keys import same_tag
from .tags import challenge_proof, refusal_proof
from .ticks import wrap

MAX_EXCHANGE_MS = 1000


@dataclass(frozen=True)
class Admission:
    """One admission the authority service signed, with the `boot` and `rev` it was issued in."""

    boot: str
    nonce: str
    end: int
    cmd: str
    ref: str
    rev: int


@dataclass(frozen=True)
class Challenge:
    """A node's answer to `challenge`, with the request's `an`, `ref` and `cmd`."""

    an: str
    nonce: str
    boot: str
    rev: int
    now: int
    end: int
    ref: str
    cmd: str
    proof: str

    def verifies(self, authority: bytes, thing: str) -> bool:
        """Tell whether `proof` is the node's, so `now`, `end`, `rev` and `boot` can be trusted."""
        want = challenge_proof(
            authority,
            thing,
            self.boot,
            self.an,
            self.nonce,
            self.rev,
            self.now,
            self.end,
            self.ref,
            self.cmd,
        )
        return same_tag(want, self.proof)

    def admission(self) -> Admission:
        """The admission this challenge issued."""
        return Admission(self.boot, self.nonce, self.end, self.cmd, self.ref, self.rev)

    def replaces_unused(self, earlier: Admission) -> bool:
        """What this challenge proves once authenticated and known to be newer."""
        return self.ref == earlier.ref and (
            self.boot != earlier.boot
            or (
                self.rev == earlier.rev
                and (self.nonce, self.end, self.cmd) != (earlier.nonce, earlier.end, earlier.cmd)
            )
        )


def may_readmit(
    authority: bytes, thing: str, admission: Admission, refusal: Mapping[str, object]
) -> bool:
    """DC-26: a refused `cmd` takes a fresh admission only on a proof in the same boot and rev."""
    boot, rev, proof = refusal.get("boot"), refusal.get("rev"), refusal.get("proof")
    if boot != admission.boot or rev != admission.rev or not isinstance(proof, str):
        return False
    want = refusal_proof(
        authority,
        thing,
        admission.boot,
        admission.nonce,
        admission.end,
        admission.cmd,
        admission.ref,
        admission.rev,
        str(refusal.get("reason")),
    )
    return same_tag(want, proof)


def replaced_unused(authority: bytes, thing: str, earlier: Admission, newer: Challenge) -> bool:
    """DC-24: a newer challenge shows an admission died unused only on a new boot or equal rev."""
    return newer.verifies(authority, thing) and newer.replaces_unused(earlier)


def admission_deadline(
    sent_ms: int, recv_ms: int, now: int, end: int, max_window_ms: int
) -> int | None:
    """DC-30: the admission's deadline on the service's monotonic clock."""
    length = wrap(end - now)
    if not 0 <= recv_ms - sent_ms <= MAX_EXCHANGE_MS or not 0 < length <= max_window_ms:
        return None
    return recv_ms + -(-length * 101 // 100)
