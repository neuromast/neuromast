# Connect an MCP client

Read a fresh simulated fact from a generic MCP client over stdio or loopback HTTP.

**Status.** The first connection uses the simulator’s read grant. The optional two-client exercise adds a simulated act grant. Complete the install in the [quickstart](../quickstart.md#read-the-first-facts). Run these commands from `src/`. Choose stdio when your client can start a child process. Choose HTTP when your client connects to a local URL.

For programming sensor boards or deploying local models, [connect a fleet](operate-a-site.md#choose-the-connection). You can attach its tools to one gateway stdio process. HTTP serves gateway tools only.

## Choose an agent profile

Try `uv run neuromast agent demo codex`. It deploys a simulated program, reopens an undelivered wake and tests the generated command over local MCP. Expect `health` to read `healthy` and `wake_replayed`, `accepted` and `sampling_stopped` to be true. The host app stays closed.

Print a profile with `uv run neuromast agent setup codex`. Replace `codex` with the profile you need. The output includes settings, first calls, instructions and wake requirements. Use `--format config` to print just the settings. Review the command and arguments before merging them. Setup leaves your client files alone.

| Profile | Connection to review | What can wake a turn |
|---|---|---|
| `codex` | [Codex TOML](connect-codex.md) | A running host or owner bridge must request the turn |
| `claude-code` | [Claude Code](connect-claude-code.md) registration arguments and stdio settings | An open session with channel support and an authorized gateway route, or a bridge |
| `claude`, `claude-duet`, `duet`, `grokbot`, `muse`, `openclaw`, `mcp` | Generic stdio command and arguments for a compatible client | A compatible host must consume the inbox or check changes on its next turn |
| `dots` | Supply `--url https://edge.example/mcp` with your own authenticated remote endpoint | Owner-registered webhook and live MCP Events subscription on an eligible route |

Generic profiles describe the transport. Verify your host supports it. The Dots example checks address syntax only. The local server provides loopback HTTP. Keep it private. A remote deployment needs separate authentication and a compatible bridge. Never put a token in the URL. A remote MCP address and a webhook receiver have different roles.

By default a local profile reads the simulated plant. The default simulator has no wake route. For an existing fleet, append `--home PATH` to setup. Run `uv run neuromast agent check codex --home PATH` to test the read-only fleet connection. This opens the fleet ledger and may apply a migration. [Review upgrades first](operate-a-site.md#upgrade-an-existing-site).

After reconnecting, compare the host's tools and access with the profile. Run its `first_read` calls in order. Check freshness and confirm simulated flags before relying on a value. [Set up wake delivery](operate-a-site.md#wake-an-agent)

For an existing fleet, the profile also includes `wake.owner_run` and `wake.turn_receipt`. These are templates for the owner. [Run a turn on a wake](operate-a-site.md#run-a-turn-on-a-wake) explains the program contract, rate limits and recovery. Keep program selection and approval outside the agent's account.

## Use stdio

Configure the client to launch `uv run --directory "$PWD" neuromast serve --sim --no-channel`. In a client configuration, use the absolute path to `src/` in place of the shell variable. Set the command to `uv` and supply the remaining words as separate arguments. Standard output carries MCP. Diagnostics go to stderr.

For a raw client, send one JSON-RPC message per line. Wait for initialization and each request response before continuing. These are scripted messages.

<!-- include: docs/_snippets/read_stdio.jsonl -->
```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"docs-stdio","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"nm_observe","arguments":{"mode":"snapshot"}}}
```

Run `uv run python docs/_snippets/read_stdio.py` to send those messages and verify the replies. The script closes stdin to end the server and removes the temporary simulator home.

The example prints this simulated result.

<!-- include: docs/_snippets/read_stdio.txt -->
```text
tools: nm_describe nm_observe
fact: soil_raw fresh simulated
```

## Use the Neuromast Python client

For a one-off stdio read, run `uv run python docs/_snippets/first_fact.py`. The example starts a server, reads facts and closes the session. [Client example](../_snippets/first_fact.py) · [Expected result](../quickstart.md#read-the-first-facts)

Use `neuromast.Client` as an async context manager when you need several calls in the same session. Use `describe()` for the site card and `observe()` for the facts. [Python client source](../../neuromast/client.py)

`request()` and `stop()` take an optional `cmd`; pass your own to record it before sending. If the reply to either is lost, because the server stopped or did not answer within `Options.timeout_s`, the client raises `neuromast.errors.UnconfirmedError`, a `ServerError` whose `cmd` names the command. The effect may have happened. Read the outcome with `command(error.cmd)` and never send the request again. [Recover from a lost link](recover-from-a-lost-link.md#a-request-lost-its-reply)

## Use loopback HTTP

Start the server in one terminal with `uv run neuromast serve --sim --http 127.0.0.1:0 --home .venv/nm-http-demo`. The scripted port `0` asks the OS for a free port. Read the full URL ending in `/mcp` on stderr.

In another terminal in `src/`, run `uv run python docs/_snippets/read_http.py URL .venv/nm-http-demo`. Replace `URL` with the URL printed by the server. The script reads the private `read.token` file from that home and sends it as a bearer token. In another HTTP client, configure `Authorization: Bearer <token>` using the same file. Keep the token local.

The HTTP script prints the same simulated tool list and fresh fact as the stdio script. A scripted HTTP status `401` means the server needs the matching bearer token. Check the server URL and home. Keep the listener on loopback. Stop it with Ctrl-C. Use a different `--home` for a fresh simulator or remove the demo folder after stopping it.

## Serve two clients from one gateway

One gateway owns the device, and one HTTP server can serve several clients. Give `--token-file` once for each token the server should accept: `uv run neuromast serve --sim --http 127.0.0.1:0 --home .venv/nm-http-demo --token-file .venv/nm-http-demo/read.token --token-file .venv/nm-http-demo/act.token`. Stderr names each principal served. Each client sends its own token as its bearer token and works under that token's grant.

- **Only the listed tokens work.** Any other token gets `401`, even one the owner issued for the same grant.
- **Grants stay apart.** A request is routed by its token. The read client's `tools/list` shows only its two tools. Its `nm_request` is refused with `field` `scope`. A session ID works only with the token that opened it.
- **Every receipt names its caller.** A receipt in `nm_observe` `mode` `log` carries the `principal` that asked for it, so one client can tell another's pulse from its own.
- **Disconnects stay apart.** When one client leaves, the other's session carries on. Liveness belongs to each principal, so one client's reads never keep another's armed window open (SP-24).
- **One gateway per home.** The server reads its token list at startup. To add a client, stop the simulator, then restart it with both `--token-file` arguments and reconnect the clients. Never start two gateways on the same home or device.
- **Stdio serves one principal.** Repeat `--token-file` only with `--http`.

The [two-clients story](../../examples/stories/two-clients/README.md) runs both clients against one simulated board.

After connection, read the available tools and their schemas. [MCP reference](../reference/index.md#mcp-tools) · [Troubleshoot startup](../troubleshooting.md#the-server-does-not-start)

[Docs home](../index.md) · [All pages](../llms.txt)
