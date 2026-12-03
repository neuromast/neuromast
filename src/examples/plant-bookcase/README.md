# Testing the bookcase watch

From `src/`, run `uv run pytest -q tests/gateway/test_bookcase.py` to exercise the scripted scenarios against simulated boards.

- The probe produces a fresh sample, an open-circuit sample, then a recovered sample. The second reader resumes from its own saved cursor and gets the original occurrence ID once.
- The gateway journals an open-circuit report ahead of a recovered reply in the same tick. Periodic reports and replies share the sequence without spurious gaps.
- The two paired identities recover in reverse order on exchanged terminal paths. A move discovered within one tick also records loss and recovery with the original identity.
- Two routes debit the same rolling allowance and reserve. Spending the reserve still leaves a subsequent probe fault locally readable. Dryness needs a commissioned threshold pinned to the current probe calibration. The replacement fixture disables the old pin until recommissioning.
- The scheduled morning occurrence is independent of both pools. The late reader retrieves the frozen lamp state and previous day's score after both sources update.
- The real CLI serves both simulated boards over pseudo-terminals with only the describe and observe tools.

Run `uv run python examples/plant-bookcase/status-replay.py` for the scripted lamp and printer readbacks.

[Local owner sequence](../../docs/showcases/plant-bookcase/gateway-watch.md)

Used by the [plant bookcase build log](../../docs/showcases/plant-bookcase/index.md).

[All pages](../../docs/llms.txt)
