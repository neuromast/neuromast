"""Scripted regression tests for the frame codec."""

import sys

import pytest

from neuromast.contract.frame import Frame, FrameError, parse_frame


def test_parse_frame_accepts_only_one_optional_line_feed() -> None:
    line = b"0\t-\t{}"
    expected = Frame(0, "-", b"{}")
    assert parse_frame(line) == parse_frame(line + b"\n") == expected

    with pytest.raises(FrameError):
        parse_frame(b"0\t-\t{\n}\n")
    with pytest.raises(FrameError):
        parse_frame(line + b"\n\n")


def test_parse_frame_reports_counter_conversion_failure_as_frame_error() -> None:
    original = sys.get_int_max_str_digits()
    limit = sys.int_info.str_digits_check_threshold
    try:
        sys.set_int_max_str_digits(limit)
        suffix = b"\t" + b"a" * 32 + b"\t{}\n"
        counter = b"1" * limit
        assert parse_frame(counter + suffix).counter == int(counter)
        with pytest.raises(FrameError):
            parse_frame(counter + b"1" + suffix)
    finally:
        sys.set_int_max_str_digits(original)
