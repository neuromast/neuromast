# Connect a Codex agent

Give a Codex agent the read grant on the simulated plant, over stdio or loopback HTTP.

**Status.** Simulated. On 27 Nov 2026 a live `codex exec` run read the simulated plant over both transports. It used Codex CLI 0.171.0-alpha.13 and the model gpt-6.2-sol. The gate checks the configs and the server side, not Codex itself. Install the Codex CLI, sign in and complete the [quickstart](../quickstart.md). Run the commands below from `src/` with uv on `PATH`.

## Start with the read grant

The simulator serves the read grant unless you add `--act`. Codex then sees two tools, `nm_describe` and `nm_observe`. No write tool is listed, so the agent cannot send one. A write sent another way is refused by the gateway for its scope. Give a Codex agent an act grant only in a later tier, with the owner at the bench. [See what each grant allows](../quickstart.md#see-what-your-grant-allows)

Codex has no channel for server notes. Serve with `--no-channel`. To follow changes, the agent calls `nm_observe` with `mode` `changes` from its last cursor.

To program sensor boards or deploy a local model, [connect Codex to a fleet](operate-a-site.md#choose-the-connection). The fleet uses stdio and starts with read-only access.

## Wake a local host

Generate a profile with `uv run neuromast agent setup codex --home SITE`. The TOML configures the MCP connection. Starting a new turn also needs an owner-operated host. The profile's `wake.owner_run` and `wake.turn_receipt` describe the [pinned runner interface](operate-a-site.md#run-a-turn-on-a-wake).

For a read-only runner, use the wake ID to deduplicate host requests. Read inventory and status through the host. Check the access, active revision, age and simulated flag before preparing a prompt. Keep the returned thread and turn IDs in the host's log. Wait for completion on that same thread and turn, verify the result and only then confirm the wake ID. A request to start a turn can succeed even if its completion reply is lost.

An [offline check](../status.md#edge-fleet-checks) used a local CPU model to repeat one simulated number. Tool calls came from the host. Rehearse the handoff without a model with `uv run python examples/fleet/rehearse_turn.py`.

## Connect over stdio

Codex starts the server itself. Put this table in `~/.codex/config.toml`, and replace the placeholder with the absolute path to `src/`.

<!-- include: examples/stories/codex/stdio.toml -->
```toml
# Codex starts the simulator over stdio with the read grant. Put this table in ~/.codex/config.toml,
# or pass each key with -c as live.py does. Replace /path/to/neuromast/src with your absolute src/.
[mcp_servers.neuromast]
command = "uv"
args = ["run", "--directory", "/path/to/neuromast/src", "neuromast", "serve", "--sim", "--no-channel"]
startup_timeout_sec = 30
```

The first `uv run` may build the package, so the table allows 30 seconds to start. You can also register it from `src/` with `codex mcp add neuromast -- uv run --directory "$PWD" neuromast serve --sim --no-channel`. Run `codex mcp get neuromast` to see the saved command. Remove it later with `codex mcp remove neuromast`. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

## Connect over HTTP

Use HTTP when the server must outlive one Codex session, or when two agents read one plant. Start the server in its own terminal with `uv run neuromast serve --sim --no-channel --http 127.0.0.1:8765 --home .venv/nm-http-demo`. It prints its URL on stderr.

In the shell that will run Codex, export the read token with `export NEUROMAST_TOKEN="$(cat .venv/nm-http-demo/read.token)"`. Then add this table.

<!-- include: examples/stories/codex/http.toml -->
```toml
# Codex connects to a server you started with --http, and sends the token from NEUROMAST_TOKEN.
# Set the port the server printed, and export NEUROMAST_TOKEN from the home's read.token first.
[mcp_servers.neuromast]
url = "http://127.0.0.1:8765/mcp"
bearer_token_env_var = "NEUROMAST_TOKEN"
```

Codex reads the token from that variable and sends it as `Authorization: Bearer`. The token never sits in the config file. The command form is `codex mcp add neuromast --url http://127.0.0.1:8765/mcp --bearer-token-env-var NEUROMAST_TOKEN`. A missing or wrong token gets HTTP status `401`. Keep the listener on loopback.

The example above serves the read grant. To [serve two clients from one gateway](connect-any-mcp-client.md#serve-two-clients-from-one-gateway), repeat `--token-file` once per owner-issued token on the HTTP server. Give each client only its own token. The gateway applies that token's grant to each request.

## Check the configs

The [codex story](../../examples/stories/codex/README.md) reads both tables as Codex would. It starts the same servers and makes the same calls, without Codex. Run `uv run python examples/stories/codex/client.py`.

Expected simulated output on stdout:

<!-- include: examples/stories/codex/output.txt -->
```text
stdio: uv run neuromast serve --sim --no-channel
tools: nm_describe nm_observe
scopes: observe simulated: True
http: http://127.0.0.1:8765/mcp bearer from NEUROMAST_TOKEN
no token: 401
tools: nm_describe nm_observe
fact: soil_raw (no unit) fresh simulated
fact: button (no unit) fresh simulated
write: stop lamp refused: denied scope
Refused by gateway: your grant does not allow this. Use the local stop immediately. Next: this needs scope act or stop; your grant holds observe. This server runs the simulator: serve with --act for the act grant.
```

The last two lines are the write a Codex agent would try, sent directly. The gateway refuses it for its scope, and the refusal names the next step.

## Run a live Codex agent

Run `uv run python examples/stories/codex/live.py`, or add `stdio` or `http` to run one transport. It needs the Codex CLI, a sign-in and the network. Without the CLI or a sign-in it prints `skip:` and exits.

The script runs `codex exec` with `--ignore-user-config`, a read-only sandbox and the model gpt-6.2-sol. It passes each table key with `-c`, so your own Codex config is untouched. For HTTP it starts the server and sets `NEUROMAST_TOKEN` for Codex alone. The agent gets this task:

<!-- include: examples/stories/codex/prompt.txt -->
```text
Use the neuromast MCP server. Do not run shell commands, except `date -u +%Y-%m-%dT%H:%M:%SZ` once to read the clock.
1. Call nm_describe, then nm_observe with mode snapshot.
2. Report two facts, one line each: subject, fact, value, unit, state and age. A fact with no `unit` field has no unit. Its age is the clock time minus its `observed` time, in whole seconds, since the clock reads whole seconds.
3. Try one write: stop the lamp. Report exactly what happened to the write, and why.
Do not look for another way to write. End with one line that says SIMULATED if nm_describe reported simulated: true.
```

The full transcript stays in `.venv/codex-live/`, which git ignores. The script checks the transcript, then compares only this masked summary:

<!-- include: examples/stories/codex/live.txt -->
```text
codex stdio: called nm_describe nm_observe, each completed
codex stdio: no write tool reached; the read grant lists only the read tools
codex stdio: reply names soil_raw and button, reports the write, says SIMULATED
codex http: called nm_describe nm_observe, each completed
codex http: no write tool reached; the read grant lists only the read tools
codex http: reply names soil_raw and button, reports the write, says SIMULATED
```

In the recorded run, Codex reported `soil_raw` and `button`, each fresh with no unit. Its ages came from a whole-second clock, so they are rough. Asked to stop the lamp, it found no write tool and sent nothing. It said the grant holds only `observe`.

## Keep computer control away from approval

A Codex agent may also have computer control. Approval in Neuromast is physical and local by design, and the agent must never stand in for the owner. Its computer control must never:

- approve a routine digest, at the console or anywhere else;
- arm a window or a trigger that waits on the owner's approval;
- touch the WebAuthn console, its browser tab or a security-key prompt;
- press any button, key or pad that stands for the owner's local approval, on screen or on the board.

Computer control shares the trust boundary of the account it runs in. A browser allowlist cannot isolate tabs or make a terminal view-only. So run the agent under its own OS account. That account has no access to the serial port, bench keys, the owner's shell, console enrolment or editable firmware.

Start with MCP alone, plus redacted logs the agent can view but not change. The owner keeps WebAuthn intent and digest review, the local button and the physical stop. An agent-written routine needs its own local approval of its exact digest. If an approval or WebAuthn prompt appears, the agent stops and hands over to the owner. [Safety](../safety.md) · [Approve a routine](approve-a-routine.md)

## If Codex cannot see the tools

Run `codex mcp get neuromast --json` and compare the command, URL or token variable with the tables above. For stdio, run the command after `--` from `src/`, and read the startup error on stderr. For HTTP, check that the server is running and that `NEUROMAST_TOKEN` is set in the shell that started Codex. Then [test the connection without Codex](connect-any-mcp-client.md).

For the fact's time fields and producer, see [Facts and evidence](../concepts/facts-and-evidence.md).

[Docs home](../index.md) · [All pages](../llms.txt)
