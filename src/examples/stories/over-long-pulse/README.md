# Over-long pulse

Show how each refusal names its enforcer, its limit and the next step.

- **Run** from `src/`: `uv run python examples/stories/over-long-pulse/client.py`.
- **Label:** simulated.
- **Asserts:** A 900 ms dry run is refused with its 500 ms bound. A 400 ms dry run reaches the node, which is inhibited after boot, and passes once the wait it names is over. A live request is refused by the authority with `field` `authority`, and its outcome is read back by `cmd`. The simulated node's clock starts at 54 s (`tick_ms`), so the wait is a few seconds, not a minute.
- **Guide:** [Quickstart](../../../docs/quickstart.md).
- **Used by:** [Press the stop and show the agent cannot clear it](../../../docs/recipes/press-the-stop.md).

[All pages](../../../docs/llms.txt)
