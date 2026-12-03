# Probe states

Show a dry pot and an unplugged probe side by side, as two `nm_observe` snapshots.

- **Run** from `src/`: `uv run python examples/stories/probe-states/client.py`.
- **Label:** simulated. The simulator's `--soil` fixture sets the probe: `Options(soil=28000)` for a dry pot and `Options(soil="open")` for an unplugged probe.
- **Asserts:** The dry pot reads 28000, fresh. The unplugged probe reads `null`, unknown, with `why` `open_circuit` and the last fresh count in `last_valid`, which the story prints in full: the count and when it was observed. `last_valid` appears only because both runs share one home, which saw the dry pot first. A raw 0 also reads as an open circuit, as on the Pico.
- **Guide:** [Troubleshooting](../../../docs/troubleshooting.md).
- **Used by:** [Catch an unplugged soil probe and recover it](../../../docs/recipes/soil-unplug.md).

[All pages](../../../docs/llms.txt)
