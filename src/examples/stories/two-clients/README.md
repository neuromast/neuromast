# Two clients

Serve one simulated board to two MCP clients at once, each under its own grant.

- **Run** from `src/`: `uv run python examples/stories/two-clients/client.py`.
- **Label:** simulated.
- **Setup:** `rig.py` starts one `neuromast serve --http` with two `--token-file` options. Client A's token names the read-only grant, `agent:second-host-1`. Client B's names the act grant, `agent:claude-code-1`.
- **Asserts:** B pulses the lamp once and the pulse completes. A reads `nm_observe` `mode` `log` and finds B's receipt with `principal` `agent:claude-code-1`. A's own pulse is refused with `field` `scope` before it reaches the gateway. B closes its session, and A keeps reading fresh facts.
- **Stand-in:** Under `neuromast serve --sim`, no agent pulse reaches the node, because the authority service shares the server's account. So `rig.py` serves this story through `neuromast serve --gateway`, as the [lost reply story](../lost-reply/README.md) does. Its authority service runs in process and stands in for one under its own account. It is marked simulated and drives only the simulated node. Its clock is set inside the design's fixture window, `approval:lamp-window-1`.
- **Agent loss:** liveness belongs to each principal. A's reads never keep B's armed window open: if B stops calling for 60 s, the window shuts (SP-24). `tests/gateway/test_executor.py` checks this.
- **Guide:** [Connect any MCP client](../../../docs/guides/connect-any-mcp-client.md).

[All pages](../../../docs/llms.txt)
