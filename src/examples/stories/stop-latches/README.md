# Stop latches

Show that a stop latches on the device and blocks later requests on that domain.

- **Run** from `src/`: `uv run python examples/stories/stop-latches/client.py`.
- **Label:** simulated.
- **Asserts:** The stop answers `safe` and latched, the thing reports the lamp latched, and a later dry run is refused with `stop_latched`.
- **Guide:** [Quickstart](../../../docs/quickstart.md).
- **Used by:** [Press the stop and show the agent cannot clear it](../../../docs/recipes/press-the-stop.md).

[All pages](../../../docs/llms.txt)
