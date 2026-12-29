# Lost reply

Send one pulse, lose its reply, and read the outcome by `cmd` without sending it again.

- **Run** from `src/`: `uv run python examples/stories/lost-reply/client.py`.
- **Label:** simulated. The simulator's `lose_reply` fixture drops two replies: the pulse's, and the gateway's read by `cmd` that follows it.
- **Timing.** After the first lookup the fixture advances its simulated clock by 500 ms and starts polling. This lets the first lookup show the unresolved pulse even on a slow machine. On a real device the report could arrive before that first lookup.
- **Asserts:** `nm_request` answers `unknown`, and `nm_observe` with `mode` `command` reads `unknown` too. After the node reports the pulse's end, the same read gives `completed`, basis `reported`, under the same receipt.
- **Stand-in:** Under `neuromast serve --sim`, no agent pulse reaches the node, because the authority service shares the server's account. So `rig.py` serves this story through `neuromast serve --gateway`. Its authority service runs in process and stands in for one under its own account. It is marked simulated and drives only the simulated node. Its clock is set inside the design's fixture window, `approval:lamp-window-1`.
- **Guide:** [Quickstart](../../../docs/quickstart.md).
- **Used by:** [Lose a reply and settle it by its command id](../../../docs/recipes/lose-a-reply.md).

[All pages](../../../docs/llms.txt)
