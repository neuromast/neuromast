# Scoped tools

Show that each grant lists only its own tools, and that a call outside the grant is refused.

- **Run** from `src/`: `uv run python examples/stories/scoped-tools/client.py`.
- **Label:** simulated.
- **Asserts:** The read grant lists two tools and the act grant six, in a fixed order. A stop under the read grant is refused with `field` `scope`.
- **Guide:** [Quickstart](../../../docs/quickstart.md).

[All pages](../../../docs/llms.txt)
