# Troubleshooting

Match common messages and refusals to their causes and next steps.

The examples use the simulated plant. The Jetson software run is labelled real.

## The server does not start

- **"is not empty; remove it to pair a new simulated plant".** The simulator's home folder is set up only in part. Neuromast refuses a partial home rather than repair it. Start with a new `--home` folder. Keep the old folder if you need its journal.
- **"the token names no principal; the owner issues one".** The token file matches no grant. Use the `read.token` or `act.token` file in the simulator's home. With several `--token-file` options, the message says which one, such as "token 2 of 2".
- **"stdio serves one principal".** Repeat `--token-file` only with `--http HOST:PORT`.
- **"serve HTTP on a loopback address; OAuth for remote clients is not built".** Streamable HTTP serves only loopback addresses. Remote access needs OAuth, which is not built.
- **"the Neuromast server did not start".** The Python client could not start `neuromast serve`. Run `uv run neuromast doctor` from the folder that holds `pyproject.toml` (`src/` in the repository, or the top folder when you have `src/` alone) and fix the first `FAIL` line.

## A call is refused

**If a stop is refused, still stopping or unconfirmed, use the local stop immediately.** Give each stop a fresh `cmd` and [check the original receipt](guides/recover-from-a-lost-link.md#a-request-lost-its-reply).

Read the `reason`, `enforcer` and `retry` fields of a structured refusal before deciding what to do next.

- **`denied`, field `scope`.** Your grant lacks the scope this call needs. The read grant holds only `observe`. Serve with `--act` for the act grant, or ask the owner.
- **`out_of_range`.** A value is outside its bound. The refusal names the field, the value you sent and the bound. Never resend that value: send a value inside the bound, with a new `cmd`.
- **`inhibited`, field `budget_lost`.** After a reboot without its budget, the node inhibits outputs for one period: 60 seconds on the simulated node. Retry after `retry_after_ms`. Every `serve --sim` start reboots the simulated node, so keep one server session or start with `--tick 60000`.
- **`denied`, field `authority`, enforcer `authority`.** Plain `serve --sim` shares the server's account and refuses direct agent writes and agent-requested routines. Dry runs and stops still reach the simulated node. The [authority setup guide](guides/set-up-the-authority.md) describes the opt-in simulated pulse exercise and the separate OS account.
- **`stop_latched`, retry `after_local_reset`.** A stop is latched on that domain. A person must reset it at the device. The simulator keeps latches in its home. To pair a new simulated plant, start in a new `--home` folder and keep the original journal.
- **`fenced`, field `target`.** An earlier command on the same output is still unknown. Read it with `nm_observe` `mode` `command`. The simulated serial gateway tries a fresh session after link loss and reads the command back. A reboot leaves the earlier command `unknown` and retains the fence. For an attached instrument, the owner can release the fence at the console after a fresh native status check. Native settlement is a separate action. A stop still passes.
- **`fault`, field `reply`, on a dry run.** The node's reply was lost, for example with the simulator's `--lose-reply` fixture. A dry run never acts. Retry after `retry_after_ms`. If the gateway recorded the dry run, `nm_observe` in `log` mode lists its receipt with `state` `dry`. For a `cmd` used only for dry runs, `command` mode shows the latest one, marked `dry`.
- **`unsupported`, field `cmd`, receipt `rcpt:none`, from `nm_observe` `mode` `command`.** This gateway found no record for that `cmd`. Check the original ID and gateway. Never resend an uncertain request. For an ordinary request, a scope refusal at the MCP server leaves no receipt. The gateway checks stop scope itself and can record a refused stop.
- **`inhibited`, field `outputs_inhibited`, from `nm_setup`.** All setup checks need every installed output domain latched and no active leases. Press the local stop and retry the check. Use `--local-stop` when starting the simulator to script that press. [Commission the simulated plant](guides/add-a-sensor-board.md#commission-the-simulated-plant)
- **`committed: false`, overlapping references.** Collect another dry or moist batch with `calibrate_point` and retry `calibrate_commit`. The raw reading remains available while the fit is void.
- **`denied`, field `approval`, on `nm_artifact`.** The install needs a live console approval for this principal, digest and target. A passed evaluation and a supported target let the owner review the request in the console. Use `status` to read the approval after the owner gives it.
- **`prereq`, field `evaluation`, on `nm_artifact`.** Call `evaluate` on the staged digest. A failed replay leaves an evaluation report for inspection and prevents installation.
- **`prereq`, field `outputs_inhibited`, or `unavailable`, field `health`, on `nm_artifact`.** Installation requires a fresh health reply for the current boot, with every stop domain on the simulated target latched. Latch all the outputs and check the node connection before retrying.
- **`denied`, field `approval`, on `run_routine`.** Test the exact routine revision with `nm_routine`, then have the owner approve that digest at the console for each output. Read progress with `nm_observe` in `command` mode using the run's `cmd`.
- **`stale_revision`, field `digest`, on `run_routine`.** Use the artifact ID and exact digest returned by the approved `nm_artifact` installation. The same revision must be installed on each target whose outputs the routine uses.
- **A routine pauses after a wait.** A directly requested routine needs a new authenticated call after the wait before it can start the next write. Read its command with `nm_observe`. If activity expires, the routine is cancelled. A measured check also cancels when the authority has no independent session for its producer.
- **`denied`, field `route`, when arming a rule.** A rule that wakes the agent needs a route the owner registered. The simulator's setup registers none, so only summary rules arm there.

## Simulated artifacts

The owner can give a separate build token to a simulator host. For the simulated example, run `uv run python -m neuromast.owner --build /tmp/nm-build-demo` with a new home. Start `uv run neuromast serve --sim --act --home /tmp/nm-build-demo` in the MCP host, read the thing ID with `nm_describe`, and latch all simulated outputs with `nm_request` using `action=stop`, `scope=<thing-id>/all` and a fresh `cmd`. Close that session. The latches persist across simulator restarts. Configure the MCP host to launch `uv run neuromast serve --sim --home /tmp/nm-build-demo --token-file /tmp/nm-build-demo/build.token`.

Approval requires the owner console and a verified authenticator gesture. The shared-account simulator exercises the console in tests. A deployed owner console requires the isolated authority and owner-only console access.

1. Read the thing ID with `nm_describe`. Call `nm_artifact` with `action=stage`, `kind=model` and `source=sim-soil-baseline@1`. Keep the returned digest.
2. Call `evaluate` with that digest and `dataset=sim-soil-labelled`. The simulated replay records misses and false alarms.
3. Call `install` with the digest, the thing ID as `target` and `approval:pending` as `approval`. The authority checks the exact bytes, offline evaluation and target before it queues the console request. The tool refuses the install until the owner approves.
4. Once the owner approves, read `status` by digest and retry `install` with its approval ID. The new simulated model first runs in shadow. It becomes active only after it passes its health check and current-boot health confirms every output domain is still latched. While cutover waits for that confirmation, a healthy incumbent with a live approval continues to publish the simulated `moisture_alert` fact. A failed model health check makes the fact blind and suspends its rules. Recovery can use a previously running digest with a live approval once the node confirms every output is latched. A fresh approval can start a new shadow run for the failed digest.

The simulator catalogue also has `sim-plant-firmware@1`. Its installation stores the exact bytes in an output-free simulation slot. For the simulated routine lifecycle, initialize a new home with `uv run python -m neuromast.owner --routine-build /tmp/nm-routine-demo` and serve it with `uv run neuromast serve --sim --act --tick 60000 --home /tmp/nm-routine-demo`. The owner-issued act token also has `build` scope in this fixture. Stage the author's exact `nm_routine propose` digest and pass `nm_routine test` before artifact evaluation. Latch all simulated outputs after that replay and before installation. Routine installation uses an output-free slot and a build approval. Any routine execution needs act authorization and its own console approvals.

## A reading looks wrong

- **The simulated device link is offline.** The gateway tries to reconnect with increasing delays between attempts. A simulator child that exits is reopened with the saved pairing and stop latches. After recovery, `nm_describe` with `what` set to `thing` shows the current `boot`, `rev`, and health.
- **No unit.** The simulated plant declares no unit for `soil_raw`, `button` or `cover`. An objective can publish the fitted `moisture_index` as a separate, dimensionless fact.
- **No age.** Use `observed` to calculate sample age when the clock is reliable. After link loss, `last_valid.age_ms` can also give the age of the historical sample. It is absent if the gateway cannot establish the elapsed time.
- **Only `basil` facts.** Both simulator grants cover the subject `basil`. The `cover` input belongs to the subject `bench`, which neither grant covers.

### A dry pot or an unplugged probe

A dry pot gives a fresh, high count. An unplugged probe returns state `unknown`, value `null` and `why: open_circuit`. Any `last_valid` count is historical.

Try both against the simulator with the probe-states story: run `uv run python examples/stories/probe-states/client.py`. It runs the simulator twice on the same home, with `Options(soil=28000)` for a dry pot and `Options(soil="open")` for an unplugged probe. It reads `nm_observe` `mode` `snapshot` each time, prints the table, then prints the unplugged probe's full `last_valid` object (simulated; your time differs):

<!-- include: examples/stories/probe-states/output.txt -->
```text
soil_raw    dry pot       unplugged probe
value       28000         null
state       "fresh"       "unknown"
why         -             "open_circuit"
last_valid  -             28000
kind        "measured"    "measured"
simulated   true          true
unplugged last_valid: {"value": 28000, "observed": "2026-11-23T03:55:00.784Z"}
```

From an MCP host, serve with `uv run neuromast serve --sim --soil 28000` or `--soil open`, then call `nm_observe` with `mode` `snapshot`. `--soil` applies when the server starts: to change the count, start the server again with the same `--home`. A higher count is drier. The simulator also treats a scripted zero count as an open circuit. `last_valid` holds the last valid count the journal kept and when it was observed, here from the dry pot before. It appears only when the same home saw an earlier valid reading: a new home started with `--soil open` gives no `last_valid`.

## Checks and runs

- **No `pip` or `python3-venv` on a Jetson (real run).** A stock JetPack image lacks both, and adding them needs root. Install the standalone uv binary in `~/.local/bin`, run `uv sync` in `src/`, and do not use `pip` there. See [Set up the Jetson camera worker](guides/set-up-the-jetson-camera-worker.md).
- **`neuromast doctor` prints "FAIL default vector inputs absent" or "FAIL MCP server entry point is unavailable" and exits 1.** The package data has no `vectors/` folder, or the `neuromast.mcp.serve` module is missing, so the install is incomplete and `serve` cannot run. Reinstall the wheel; `neuromast conformance run --vectors DIR` still replays a folder you supply.
- **The server exits while running.** Check stderr for the gateway error and start the server again with the same home.

### External validators

From `src/`, run `scripts/check-external` after `scripts/bootstrap`. It needs `npx`, `curl`, `jq` and a Node.js version supported by the pinned Inspector. See the script for the pinned tool version. [External check script](../scripts/check-external) It may download the pinned Agent Skills validator and MCP Inspector on first use. Inspector checks discovery or initialization, tool schemas, a snapshot, the world resource and the first-run prompt over stdio and bearer-authenticated loopback HTTP. It uses temporary simulator homes and the read grant. Results are simulated.

For registry validation, run `mcp-publisher validate server.json` with the [official publisher CLI](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/cli/commands.md#mcp-publisher-validate) when you can send the manifest to the registry's validation API. The regular `scripts/check` covers the registry schema subset and launch arguments offline.

See [structured refusal codes](reference/refusals.md) or follow the [lost link guide](guides/recover-from-a-lost-link.md).

[All pages](llms.txt)
