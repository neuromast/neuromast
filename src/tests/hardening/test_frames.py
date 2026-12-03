"""Simulated byte-stream properties, using the contract codec and the reference node."""

import sys
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from neuromast.contract.frame import FrameError, encode_frame, parse_frame
from neuromast.sim.port import Clock, SimPort
from tests.support import SERIAL, Gateway, session

BODIES = st.binary(max_size=200).map(lambda data: data.replace(b"\n", b"").replace(b"\t", b""))
COUNTERS = st.integers(min_value=0, max_value=2**32 - 1)
KEYS = st.binary(min_size=32, max_size=32)


@given(
    line=st.one_of(
        st.binary(max_size=800),
        st.sampled_from([row["line"].encode() for row in SERIAL]),
        st.builds(encode_frame, st.none() | KEYS, COUNTERS, BODIES),
    )
)
def test_parse_frame_round_trips_or_refuses(line: bytes) -> None:
    try:
        frame = parse_frame(line)
    except FrameError:
        return
    # parse_frame accepts an optional terminator for callers that already split the stream.
    ending = b"\n" if line.endswith(b"\n") else b""
    rebuilt = b"\t".join((str(frame.counter).encode(), frame.tag.encode(), frame.body))
    assert rebuilt + ending == line


@given(first=BODIES, second=BODIES)
def test_frame_body_contains_no_line_feed(first: bytes, second: bytes) -> None:
    with pytest.raises(FrameError):
        parse_frame(b"0\t-\t" + first + b"\n" + second + b"\n")


def test_counter_over_runtime_digit_limit_is_refused_cleanly() -> None:
    original = sys.get_int_max_str_digits()
    limit = sys.int_info.str_digits_check_threshold
    try:
        sys.set_int_max_str_digits(limit)
        with pytest.raises(FrameError):
            parse_frame(b"1" * (limit + 1) + b"\t" + b"a" * 32 + b"\t{}\n")
    finally:
        sys.set_int_max_str_digits(original)


@given(key=KEYS, counter=COUNTERS, body=BODIES, data=st.data())
def test_flipping_one_bit_never_verifies(
    key: bytes, counter: int, body: bytes, data: st.DataObject
) -> None:
    line = encode_frame(key, counter, body)
    assert parse_frame(line).verifies(key)
    bit = data.draw(st.integers(min_value=0, max_value=len(line) * 8 - 1))
    offset, shift = divmod(bit, 8)
    damaged = line[:offset] + bytes([line[offset] ^ (1 << shift)]) + line[offset + 1 :]
    try:
        frame = parse_frame(damaged)
    except FrameError:
        return
    assert not frame.verifies(key)


def _health_lines(gateway: Gateway, count: int) -> list[bytes]:
    assert gateway.keys is not None
    return [
        encode_frame(
            gateway.keys.g2d,
            gateway.sent + index,
            f'{{"jsonrpc":"2.0","id":{index},"method":"health","params":{{}}}}'.encode(),
        )
        for index in range(1, count + 1)
    ]


@given(count=st.integers(2, 8), data=st.data())
def test_joined_lines_survive_arbitrary_chunking(count: int, data: st.DataObject) -> None:
    gateway = session()
    stream = b"".join(_health_lines(gateway, count))
    cuts = data.draw(st.lists(st.integers(0, len(stream)), max_size=24))
    received: list[dict[str, Any]] = []
    for start, end in zip(sorted([0, *cuts]), sorted([*cuts, len(stream)]), strict=True):
        received.extend(gateway.take(gateway.exchange(stream[start:end])))
    assert [reply["id"] for reply in received] == list(range(1, count + 1))


@given(extra=st.sampled_from([0, 1, 2, 512, 1024]) | st.integers(0, 1024), data=st.data())
def test_receive_limit_counts_entire_line(extra: int, data: st.DataObject) -> None:
    gateway = session()
    assert gateway.keys is not None
    first, second = _health_lines(gateway, 2)
    body = parse_frame(first).body
    limit = gateway.port.node.rx
    line = encode_frame(
        gateway.keys.g2d, gateway.sent + 1, body + b" " * (limit - len(first) + extra)
    )
    cut = data.draw(st.integers(0, len(line) - 1))
    assert gateway.exchange(line[:cut]) == []
    if extra:
        replies = gateway.take(gateway.exchange(line[cut:] + second))
    else:
        replies = gateway.take(gateway.exchange(line[cut:]))
    assert len(replies) == 1 and "result" in replies[0]
    assert replies[0]["id"] == (2 if extra else 1)


@given(delay=st.sampled_from([0, 1, 499, 500, 501, 502]))
def test_partial_line_timeout_at_and_around_boundary(delay: int) -> None:
    port = SimPort(Clock())
    probe = encode_frame(None, 0, b'{"jsonrpc":"2.0","id":1,"method":"describe","params":{}}')
    assert port.node.feed(probe[:-1]) == []
    port.clock.ms += delay
    replies = port.node.feed(probe[-1:] + probe)
    assert len(replies) == (2 if delay <= 500 else 1)
