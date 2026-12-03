# Claude Code

Start the server command that `add.sh` registers with Claude Code, and read the site card.

- **Run** from `src/`: `uv run python examples/stories/claude-code/client.py`.
- **Label:** simulated.
- **Asserts:** The command after `--` starts, lists the read grant's two tools and returns a simulated site card. It does not run Claude Code.
- **Guide:** [Connect Claude Code](../../../docs/guides/connect-claude-code.md).

[All pages](../../../docs/llms.txt)
