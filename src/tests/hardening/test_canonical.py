"""Simulated JSON properties and record digests from the shipped golden vectors."""

import json
import math
from typing import cast

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from neuromast.contract.canonical import Json, canonical_json, digest
from neuromast.data import VECTORS

SCALARS = st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=20)
NUMBERS = st.floats(allow_nan=False, allow_infinity=False, width=64)
LEAVES: st.SearchStrategy[Json] = st.one_of(
    st.none(), st.booleans(), st.integers(-(2**53) + 1, (2**53) - 1), NUMBERS, SCALARS
)
JSON_VALUES = st.recursive(
    LEAVES, lambda child: st.lists(child, max_size=6) | st.dictionaries(SCALARS, child, max_size=6)
)
MAX_SAFE_INTEGER = (1 << 53) - 1
DIGEST_METADATA = {"revision", "digest", "state", "approval", "tuned"}


def _utf16_units(text: str) -> tuple[int, ...]:
    units: list[int] = []
    for char in text:
        point = ord(char)
        if point < 0x10000:
            units.append(point)
        else:
            high, low = divmod(point - 0x10000, 0x400)
            units.extend([0xD800 + high, 0xDC00 + low])
    return tuple(units)


def _parse_binary64_integer(text: str) -> int | float:
    value = int(text)
    return value if abs(value) <= MAX_SAFE_INTEGER else float(text)


@given(value=JSON_VALUES)
def test_canonical_json_round_trip(value: Json) -> None:
    canonical = canonical_json(value)
    decoded = cast(Json, json.loads(canonical, parse_int=_parse_binary64_integer))
    assert decoded == value
    assert canonical_json(decoded) == canonical


@given(members=st.dictionaries(SCALARS, LEAVES, max_size=15))
@example(members={"דּ": 1, "😀": 2, "é": 3, "e\u0301": 4, "\n": 5, "\x00": 6})
def test_canonical_key_order_is_utf16_and_independent_of_insertion(
    members: dict[str, Json],
) -> None:
    forward = canonical_json(members)
    assert canonical_json(dict(reversed(list(members.items())))) == forward
    assert list(json.loads(forward)) == sorted(members, key=_utf16_units)


@given(value=NUMBERS, negative=st.booleans())
@example(value=0.0, negative=True)
@example(value=1e-6, negative=False)
@example(value=1e-7, negative=False)
@example(value=1e20, negative=False)
@example(value=1e21, negative=False)
@example(value=5e-324, negative=False)
def test_canonical_number_forms(value: float, negative: bool) -> None:
    signed = math.copysign(value, -1 if negative else 1)
    text = canonical_json(signed).decode()
    assert float(text) == signed
    if not signed:
        assert text == "0"
        return
    exponential = abs(signed) < 1e-6 or abs(signed) >= 1e21
    assert ("e" in text) == exponential
    mantissa, _, exponent = text.partition("e")
    if exponential:
        sign = "+" if int(exponent) >= 0 else "-"
        assert exponent == f"{sign}{abs(int(exponent))}"
    if "." in mantissa:
        assert not mantissa.endswith("0")


@given(text=SCALARS)
@example(text='café e\u0301 😀 "\\ \t\x00 \u2028')
def test_canonical_unicode_is_emitted_as_utf8_without_normalizing(text: str) -> None:
    encoded = canonical_json(text)
    assert json.loads(encoded) == text
    assert encoded == json.dumps(text, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("filename", ["routine.json", "objective.json", "rule-acting.json"])
def test_canonical_digest_matches_packaged_vector(filename: str) -> None:
    record = json.loads((VECTORS / "fixtures" / "records" / filename).read_text())
    core = cast(
        Json, {name: value for name, value in record.items() if name not in DIGEST_METADATA}
    )
    assert digest(canonical_json(core)) == record["digest"]
