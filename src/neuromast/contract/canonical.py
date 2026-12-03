"""Canonical JSON (RFC 8785) for record digests, and the compact JSON the vectors print."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import TypeAlias

Json: TypeAlias = "bool | int | float | str | Sequence[Json] | Mapping[str, Json] | None"


def digest(data: bytes) -> str:
    """Return `sha256:` and the 64 lower-case hex characters of the SHA-256 of `data`."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def wire_json(value: Json) -> str:
    """Serialise compactly in ASCII, keeping member order, as the golden vectors do."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def canonical_json(value: Json) -> bytes:
    """Serialise by RFC 8785: sorted names, no white space, ECMAScript numbers, UTF-8."""
    return _canonical(value).encode("utf-8")


def _canonical(value: Json) -> str:
    if value is None or isinstance(value, bool | str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        return _number(float(value)) if abs(value) >= 1 << 53 else str(value)
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, Mapping):
        names = sorted(value, key=lambda name: name.encode("utf-16-be"))
        members = (_canonical(name) + ":" + _canonical(value[name]) for name in names)
        return "{" + ",".join(members) + "}"
    return "[" + ",".join(_canonical(item) for item in value) + "]"


def _number(value: float) -> str:
    """Format a double as ECMAScript's Number.prototype.toString does."""
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("canonical JSON has no NaN or infinity")
    if value == 0:
        return "0"
    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    assert isinstance(exponent, int)
    text = "".join(map(str, digits)).rstrip("0") or "0"
    point = len(digits) + exponent
    if 0 < point <= 21:
        body = text.ljust(point, "0") if len(text) <= point else text[:point] + "." + text[point:]
    elif -6 < point <= 0:
        body = "0." + "0" * -point + text
    else:
        mantissa = text[0] + ("." + text[1:] if len(text) > 1 else "")
        body = f"{mantissa}e{point - 1:+d}"
    return ("-" if sign else "") + body
