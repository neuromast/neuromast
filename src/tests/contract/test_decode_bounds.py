"""Scripted regression tests: numbers beyond a double and over-deep nesting are parse errors."""

import pytest

from neuromast.contract.messages import PARSE_ERROR, MessageError, Result, decode


@pytest.mark.parametrize(
    "number",
    [b"1e400", b"-1e999", b"1" + b"0" * 400, b"-" + b"9" * 400],
    ids=["1e400", "-1e999", "10**400", "-(10**400-1)"],
)
def test_a_number_beyond_a_double_is_a_parse_error(number: bytes) -> None:
    with pytest.raises(MessageError) as caught:
        decode(b'{"jsonrpc":"2.0","id":7,"result":{"x":' + number + b"}}")
    assert caught.value.code == PARSE_ERROR


def test_numbers_within_a_double_decode_unchanged() -> None:
    body = b'{"jsonrpc":"2.0","id":7,"result":{"a":1.5e308,"b":9007199254740993,"c":-0.25}}'
    assert decode(body) == Result(7, {"a": 1.5e308, "b": 9007199254740993, "c": -0.25})


@pytest.mark.parametrize("depth", [10_000, 200_000])
@pytest.mark.parametrize(("open", "close"), [(b"[", b"]"), (b'{"a":', b"}")])
def test_nesting_deeper_than_the_parser_is_a_parse_error(
    depth: int, open: bytes, close: bytes
) -> None:
    body = open * depth + (b"1" if open != b"[" else b"") + close * depth
    with pytest.raises(MessageError) as caught:
        decode(body)
    assert caught.value.code == PARSE_ERROR
