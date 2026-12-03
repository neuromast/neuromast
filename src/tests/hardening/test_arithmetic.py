"""Simulated clock, deadline and budget checks across counter and period boundaries."""

# The MicroPython node duplicates the portable arithmetic, so check both implementations.
# pyright: reportPrivateUsage=false

from hypothesis import example, given
from hypothesis import strategies as st

from neuromast.contract.authority import MAX_EXCHANGE_MS, admission_deadline
from neuromast.contract.ticks import TICK_MOD, diff, wrap
from neuromast.node import core
from tests.support import session

HALF = TICK_MOD // 2
TICKS = st.integers(0, TICK_MOD - 1)


@given(base=TICKS, offset=st.integers(-HALF, HALF - 1), revolutions=st.integers(-10, 10))
@example(base=TICK_MOD - 1, offset=1, revolutions=0)
@example(base=0, offset=-HALF, revolutions=0)
@example(base=0, offset=-1, revolutions=0)
def test_tick_distance_survives_wrap(base: int, offset: int, revolutions: int) -> None:
    full = base + offset + revolutions * TICK_MOD
    tick = wrap(full)
    assert 0 <= tick < TICK_MOD
    assert (full - tick) % TICK_MOD == 0
    assert diff(tick, base) == offset
    assert core._diff(tick, base) == offset


@given(
    now=TICKS,
    sent=st.integers(0, 10**12),
    exchange=st.integers(-1, MAX_EXCHANGE_MS + 1),
    length=st.integers(-1, 5000),
    extra=st.integers(-1, 1),
)
@example(now=TICK_MOD - 1, sent=0, exchange=MAX_EXCHANGE_MS, length=1, extra=0)
@example(now=0, sent=0, exchange=MAX_EXCHANGE_MS + 1, length=1, extra=0)
@example(now=0, sent=0, exchange=0, length=0, extra=1)
@example(now=0, sent=0, exchange=0, length=1, extra=-1)
def test_admission_deadline_matches_exact_rounded_duration(
    now: int, sent: int, exchange: int, length: int, extra: int
) -> None:
    receive = sent + exchange
    max_window = max(0, length + extra)
    end = (now + length) % TICK_MOD
    deadline = admission_deadline(sent, receive, now, end, max_window)
    if not (0 <= exchange <= MAX_EXCHANGE_MS and 1 <= length <= max_window):
        assert deadline is None
    else:
        assert deadline is not None
        # An integer ceiling is the least whole tick that covers 101% of the interval.
        assert (deadline - receive - 1) * 100 < length * 101 <= (deadline - receive) * 100


@given(start=st.integers(0, 2 * TICK_MOD), length=st.integers(0, core.PERIOD_MS * 3))
@example(start=core.PERIOD_MS - 1, length=2)
@example(start=TICK_MOD - 1, length=2)
@example(start=core.PERIOD_MS, length=0)
def test_budget_partitions_half_open_intervals(start: int, length: int) -> None:
    end = start + length
    period = core.PERIOD_MS
    first = start // period
    last = (end - 1) // period
    expected = (
        [
            (index, min(end, (index + 1) * period) - max(start, index * period))
            for index in range(first, last + 1)
        ]
        if length
        else []
    )
    split = core._parts(start, end)
    assert split == expected
    assert sum(ms for _, ms in split) == length


@given(carry=st.integers(1, 499))
@example(carry=1)
@example(carry=499)
def test_budget_is_charged_to_each_side_of_period_boundary(carry: int) -> None:
    boundary = 2 * core.PERIOD_MS
    gateway = session(at=boundary - (500 - carry))
    assert gateway.write("lamp", {"for_ms": 500}, "cross")["state"] == "running"
    gateway.port.clock.ms = boundary + carry
    gateway.poll()
    assert gateway.write("lamp", {"for_ms": 500}, "next")["state"] == "running"
    gateway.port.clock.ms += 500
    gateway.poll()
    left = 500 - carry
    health = gateway.call("health", {})
    dry = {"ref": "lamp", "cmd": "dry", "rev": health["rev"], "dry": True}
    assert gateway.call("write", dry | {"args": {"for_ms": left}}) == {
        "cmd": "dry",
        "dry": True,
    }
    refused = gateway.call("write", dry | {"args": {"for_ms": left + 1}})
    assert (refused["reason"], refused["bound"]) == ("over_budget", left)
