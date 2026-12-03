# Connect an MCP client

Read a fresh simulated fact from a generic MCP client over stdio or loopback HTTP.

**Status.** Simulated and read-only. Complete the install in the [quickstart](../quickstart.md#read-the-first-facts). Run these commands from `src/`. Choose stdio when your client can start a child process. Choose HTTP when your client connects to a local URL.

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
- **One gateway per home.** Don't start a second `neuromast serve` on the same home or device. Add the second token to the server that is already running instead.
- **Stdio serves one principal.** Repeat `--token-file` only with `--http`.

The [two-clients story](../../examples/stories/two-clients/README.md) runs both clients against one simulated board.

After connection, read the available tools and their schemas. [MCP reference](../reference/index.md#mcp-tools) · [Troubleshoot startup](../troubleshooting.md#the-server-does-not-start)

[Docs home](../index.md) · [All pages](../llms.txt)
