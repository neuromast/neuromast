"""Times and durations an agent sends are read or refused as a value error, never a crash."""

import pytest

from neuromast.gateway.times import iso, since

NOW = 1_795_000_000_000


@pytest.mark.parametrize("text", ["P99999999999999999999W", "P5000000W", "PT99999999999999999999S"])
def test_a_duration_back_past_year_one_is_a_value_error(text: str) -> None:
    # The MCP seam turns ValueError into a refusal; OverflowError used to escape it.
    with pytest.raises(ValueError, match="out of range"):
        since(text, NOW)


def test_the_longest_readable_span_still_formats() -> None:
    assert iso(since("0001-01-01T00:00:00Z", NOW)) == "0001-01-01T00:00:00Z"
    assert iso(since("P100000W", NOW)).endswith("Z")
