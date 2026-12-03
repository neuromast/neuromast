"""The authority service's judgements reproduce every case of authority-nm05.jsonl."""

from dataclasses import replace
from typing import Any

import pytest

from neuromast.contract.authority import (
    Admission,
    Challenge,
    admission_deadline,
    may_readmit,
    replaced_unused,
)
from neuromast.contract.tags import challenge_proof

from .support import AUTHORITY, THING, jsonl


@pytest.mark.parametrize("case", jsonl("authority-nm05.jsonl"), ids=lambda case: case["case"][:60])
def test_case(case: dict[str, Any]) -> None:
    given = case["given"]
    if case["rule"] == "DC-26":
        readmit = may_readmit(AUTHORITY, THING, Admission(**given["admission"]), given["refusal"])
        assert ("readmit" if readmit else "uncertain") == case["expect"]
    elif case["rule"] == "DC-24":
        earlier, newer = Admission(**given["earlier"]), Challenge(**given["newer"])
        dead = replaced_unused(AUTHORITY, THING, earlier, newer)
        assert ("dead_now" if dead else "wait_until_end") == case["expect"]
    else:
        deadline = admission_deadline(**given)
        assert ("refuse" if deadline is None else deadline) == case["expect"]


def test_a_forged_challenge_shows_nothing() -> None:
    case = jsonl("authority-nm05.jsonl")[6]["given"]
    newer: dict[str, Any] = {**case["newer"], "proof": "0" * 32}
    forged = Challenge(**newer)
    assert not replaced_unused(AUTHORITY, THING, Admission(**case["earlier"]), forged)


def test_the_same_admission_is_not_proven_replaced() -> None:
    challenge = Challenge("01" * 8, "02" * 8, "b1", 1, 10, 20, "lamp", "c1", "")
    proof = challenge_proof(
        AUTHORITY,
        THING,
        challenge.boot,
        challenge.an,
        challenge.nonce,
        challenge.rev,
        challenge.now,
        challenge.end,
        challenge.ref,
        challenge.cmd,
    )
    signed = replace(challenge, proof=proof)
    assert not replaced_unused(AUTHORITY, THING, signed.admission(), signed)


def test_a_negative_exchange_duration_is_refused() -> None:
    assert admission_deadline(sent_ms=20, recv_ms=19, now=10, end=20, max_window_ms=10) is None
