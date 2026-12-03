# Codex

Check the two Codex configs against the simulator, and run a live Codex agent on the read grant.

- **Run** from `src/`: `uv run python examples/stories/codex/client.py`.
- **Label:** simulated.
- **Asserts:** `stdio.toml` starts the read-grant server, and `http.toml` reaches it with the bearer token from its variable. Both list only `nm_describe` and `nm_observe`. A request without the token gets `401`. A stop sent under the read grant is refused for its scope. It does not run Codex.
- **Live run:** `uv run python examples/stories/codex/live.py` runs `codex exec` with `prompt.txt`. It needs the Codex CLI, a sign-in and the network, and prints `skip:` without them. It keeps the transcript in `.venv/codex-live/` and compares a masked summary with `live.txt`. It passed on both transports on 27 Nov 2026 against the simulated plant.
- **Guide:** [Connect a Codex agent](../../../docs/guides/connect-codex.md).

[All pages](../../../docs/llms.txt)
