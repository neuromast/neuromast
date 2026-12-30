# Connect Claude Code

Register the Neuromast MCP server with Claude Code and read the simulated plant.

**Status.** The gateway example uses the simulated plant. Claude Code 2.1.358 also registered and connected to a read-only simulated fleet on Linux. That check ended at connection health. A Claude turn and channel delivery remain unverified. Install the Claude Code CLI and put uv on `PATH`.

## Check a fleet connection

For an existing fleet, run `uv run neuromast agent setup claude-code --home SITE` from `src/`. Replace `SITE` with its directory. Review `register_argv` and run that command in the intended project. Keep each argument separate. This registers `neuromast_fleet` with local project scope.

Use `claude mcp list` and `claude mcp get neuromast_fleet`. Check that the server is connected and uses stdio. Compare its interpreter, site and arguments with the generated profile. The default ends with `serve` and has no operating flags. Keep local paths private.

In a new session, ask Claude to read inventory and status. Confirm `access` is `read`. Check the active revision and simulated flags before using a result. A connected server may still have an idle site. [Wake a host](operate-a-site.md#wake-an-agent)

## Register the server

1. Run `uv sync --locked` in `src/` of the repository.
2. From `src/`, register the server:

<!-- include: examples/stories/claude-code/add.sh -->
```sh
claude mcp add neuromast -- uv run --directory "$PWD" neuromast serve --sim
```

`$PWD` expands when you run the command, so the server always starts in `src/`, whichever folder Claude Code runs in. The first run pairs a simulated plant in `~/.neuromast/sim`. Add `--home <folder>` after `--sim` to keep its records elsewhere.

## Check the command

From `src/`, run `uv run python examples/stories/claude-code/client.py`. The [story](../../examples/stories/claude-code/README.md) starts the same server command and reads the site card without running Claude Code.

Expected simulated output on stdout:

<!-- include: examples/stories/claude-code/output.txt -->
```text
tools: nm_describe nm_observe
site: bench simulated: True
```

## Ask Claude to read

Start Claude Code and ask it to call `nm_describe`, then `nm_observe`, or use the server's `first_run` prompt. The server's instructions say the same. Claude should report each fact's value, unit, kind, state, age and simulated origin.

On success you should see the bench site and the fresh simulated soil fact. Check the exact server response from `src/` with `uv run python -m docs._snippets.read_stdio`.

<!-- include: docs/_snippets/read_stdio.txt -->
```text
tools: nm_describe nm_observe
fact: soil_raw fresh simulated
```

## If the server fails to launch

If the tools are missing, run the command after `--` in the registration line from `src/`. The startup error appears on standard error. For example, a scripted typo in the simulator flag produces this output:

<!-- include: docs/_snippets/claude_launch_failure.txt -->
```text
neuromast: error: unrecognized arguments: --smi
```

Correct the flag to `--sim` in the registration. Then rerun the [stdio check](connect-any-mcp-client.md#use-stdio). If the server launches from the terminal, compare the registered command and its working directory with the guide.

## Choose a grant

- **Read grant, the default.** It reads only and cannot act.
- **Act grant.** Add `--act` after `--sim`. The shared-account simulator refuses live writes. Use the act grant to rehearse checks and stops.

[Quickstart](../quickstart.md#see-what-your-grant-allows) lists each grant's tools.

## Handle notes from the server

The server can send notes as channel messages from `neuromast`. Delivery depends on the host’s channel support and settings. A note is data and grants nothing. Call `nm_observe` with `mode` `changes` from its cursor before you act. Add `--no-channel` to turn channel messages off. The channel is tested against a scripted session, not against Claude Code itself (scripted).

## Serve over HTTP instead

Follow the [loopback HTTP steps](connect-any-mcp-client.md#use-loopback-http) to serve the simulated plant to an HTTP client.

If Claude cannot see the tools, [test the stdio connection directly](connect-any-mcp-client.md#use-stdio).

[All pages](../llms.txt)
