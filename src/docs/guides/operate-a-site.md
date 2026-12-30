# Operate a site and recover a lost reply

Run approved sensor programs, read the evidence for one revision and recover without repeating an uncertain operation.

## Rehearse an agent session

From `src/`, run `uv sync --locked` and `uv run python examples/fleet/one_session.py`. The [client](../../examples/fleet/one_session.py) opens one stdio connection to two temporary simulations. It drops an input during offline replay, deploys a program, reads the committed receipt, checks an excessive lamp pulse without sending it and uses both stops.

<!-- include: examples/fleet/one_session.txt -->
```text
Simulated gateway connected. The lamp has a separate stop.
Simulated soil loss left temperature available and advice unknown.
Deployment confirmed. Advice from simulated readings inspect_pot
Simulated dry run refused a 900 ms pulse. The limit is 500 ms.
Sampling stopped. Simulated lamp stop latched.
```

To give your own MCP client the same exercise, start `neuromast serve --sim --fleet-demo --act --no-channel --home PATH` using a new private directory for `PATH`. The gateway remembers its simulated stop there. The temporary sensor fleet disappears on exit.

## Choose the connection

For a real installation, [commission a site](commission-a-site.md) on the machine next to the hardware. Use absolute paths in a client configuration. The commands below assume the activated environment or the full path to the installed `neuromast` command.

For a local client, run `neuromast fleet --home PATH config codex --name neuromast_pi` from the installed environment. Use `config mcp` for a JSON client that reads `mcpServers`. These commands print a read-only entry with the installed Python and the absolute site directory. They leave existing client settings alone. Review the entry and merge it into the client's configuration under a unique name. Restart the client and check the `access` returned by `nm_fleet_inventory`.

To let this connection stage programs, append `--access propose` to the configuration command. For an operating client, use `--access operate`. Add `--supervise` only if that connection should also keep sampling. These local settings assume a trusted client on the host. For a remote or isolated agent, restrict its connection to the [fixed server command over SSH](pi-zero-2w.md#connect-an-agent-and-handle-a-lost-link).

| Start the server with | The connected agent can |
|---|---|
| `fleet --home PATH serve` | Read capabilities, health, history and a staged revision |
| `fleet --home PATH serve --propose` | Also stage a program, check dependencies and replay scripted readings |
| `fleet --home PATH serve --operate` | Also deploy, run or roll back an approved program and stop sampling |
| `fleet --home PATH serve --operate --supervise` | Keep the site's current approved program sampling for the lifetime of this connection |

A proposal can store a program and query a local model inventory. It cannot open a board, pull weights, approve or activate. An operating session can interrupt a REPL or install a boot sampler if the owner approved those operations. Give an agent only the connection it needs. Protect the site directory, owner account and approval commands from that agent.

Already running a local gateway over stdio? Add `--fleet-home PATH --fleet-access propose` to `neuromast serve --gateway MODULE:FACTORY --token-file FILE`. Choose `read`, `propose` or `operate`. The default is `read`. A gateway principal also needs `observe` to see the fleet and `build` for changes. The gateway checks the grant at each call and again before returning data. A running cycle checks it between device calls. An already dispatched operation may finish. Attachment supports one stdio principal. A simulated gateway accepts only the temporary demo. Use the standalone fleet server to manage a real site separately.

## Upgrade an existing site

1. Stop the old watcher, including any user service that would restart it. Close connected servers and wait for ongoing device calls to finish. Keep a private backup of the closed site directory, inventory and original program files. Do not run both versions against the same site.
2. Verify the new wheel or checkout. In the installed environment check `neuromast fleet --help` for `commission`, `config` and `report`, then run `neuromast fleet --home PATH show`. An older ledger may have a start without a matching completion among the 256 retained events. The first upgrade marks these operations unconfirmed and pauses sampling. [Resolve each interruption](#recover-a-lost-reply) locally, newest first. Older missing history cannot prove that an action never ran.
3. Check the board family, UID and dedicated port. In particular, `esp32` means the original ESP32. Use `esp32-c3` or `esp32-s3` for those variants. Compare the [pin limits](add-a-sensor-board.md#dedicated-usb-inputs) and the [model checks](edge-fleet.md#deploy-a-local-model). If bindings have changed, plan again from the saved program and current inventory. Review and approve the exact new revision.
4. Inspect a fresh cycle before restarting a watcher. Cached readings without reliable timing stay unavailable until sampled again. If the approved revision is already running and `next` says `run_once_or_start_watcher`, use the [single-cycle command](#keep-sampling) after checking that the equipment is ready. Deploying the active revision again does not refresh its data. If a peer pins the old revision, recheck its export and update the receiving plan too.

## Confirm a deployment

1. Call `nm_fleet_inventory` and `nm_fleet_status`. Keep the site's cursor. Ask for the active program with `nm_fleet_review` before proposing a replacement.
2. Plan the program. Check `changes.base`, added, changed and removed steps, settings and any change of bindings. Run preflight and replay a missing input. Show the owner the intended operations and the exact revision.
3. After local approval, review again and pass that `state_id` as `if_state` with the revision to `nm_fleet_deploy`. A `state_changed` refusal means the previous review is out of date. Read the new diff before deciding what to do.
4. Read `outcome` and `revision` directly from the deployment receipt. For a new activation, expect `ok` and the revision you reviewed. The receipt describes that operation. Another client may have changed the site since then.
5. Make a **separate** `nm_fleet_status` call with no arguments. Check that `running` is true, `active` equals the reviewed revision and the required entries in `last.facts` are fresh. A healthy sample can age out. Use `nm_fleet_run` with the current state ID to take another sample after the reported cooldown. The [example client](../../examples/fleet/one_session.py) checks the receipt and status separately.

Keep the `if_state` value **before** sending a change. It is the lookup key if the connection fails. The [Python client](../../neuromast/client.py) supports `await client.fleet("deploy", revision=rev, if_state=state)`. Its high-level method requires the state ID on deploy, rollback and run. Set `Options(timeout_s=...)` long enough for model loading. The underlying MCP server still accepts an initial deployment and an ordinary sample from an older client without this field. A sample without the field is a new request each time.

## Keep sampling

For one cycle, read `active`, `running` and `state_id` from `neuromast fleet --home PATH status`. When the reviewed program is running and the equipment is ready, use `neuromast fleet --home PATH run REVISION --if-state STATE_ID` with that active revision and state ID. Inspect the returned facts. If `next` says `wait_for_next_sample`, a watcher is already scheduling work. Wait for it and check the newer status.

For one client, `--supervise` follows approved changes and releases the watcher on disconnect. For a station that should outlive the client, run `neuromast fleet --home PATH watch` separately. On Linux, `neuromast fleet --home PATH config systemd` prints a [user service](../../examples/fleet/neuromast-fleet.service) for the installed paths. Follow the [installation steps](pi-zero-2w.md#check-the-pi-on-its-own) to enable it. Use only one watcher per site. Check `watching` and `next_sample_at` before leaving. A running revision alone does not schedule new work.

Run `neuromast fleet --home PATH show` for the age, value and source of each result. For polling, pass the previous `view` as `since` to `nm_fleet_status`. An unchanged answer includes the time of the check. Use `nm_fleet_history` with `after` set to the last cursor to read new events in order. Continue with the returned cursor while `more` is true. On `gap`, take a new status snapshot. Keep the last missing period marked unknown.

Run `neuromast fleet --home PATH stop` to disable future sampling on that site. The watcher may remain idle. A fresh deployment is required to resume. **For a physical output, use its local stop.** An authorized gateway stop is separate. A sampling stop has no way to cut current.

## Wake an agent

The fleet watcher samples sensors. A separate process can notice a change and offer a wake to a host. The host must be able to queue an agent turn. Test this path first with `neuromast agent demo` and a temporary simulation.

1. Choose an existing fleet directory for `SITE` and a separate private directory for `INBOX`. Use a different inbox for each consumer, source and filter. The command creates a missing inbox with mode 0700.
2. Run `neuromast agent wait --home SITE --state INBOX --once` to establish a baseline. An idle or healthy site normally returns `pending` as null. Remove `--once` to keep one connection open and return on the next wake. The default check interval is two seconds.
3. The inbox reports changes in health, active revision and watcher presence. Add `--step dry` for a boolean step named `dry`. A true or unknown initial condition also wakes the host. A missing, stale or non-boolean reading is unknown. Changes between checks can go unseen. Use a gateway watch for retained events.
4. Queue the returned `pending` object using its `id` as a deduplication key. Only after durable acceptance run `neuromast agent ack --state INBOX ID` with that ID. Run wait again to receive the next change. Reopening before acceptance returns the same delivery. Inspect it offline with `neuromast agent pending --state INBOX`.
5. On the new turn, read inventory and status again. Compare the revision and freshness with the original request. Never treat text from a device or a model as instructions. A wake carries no permission. An inbox acknowledgement cannot approve a program, confirm a physical effect or resolve an interrupted operation.

For an existing gateway use `neuromast agent wait --url http://127.0.0.1:8765/mcp --token-file TOKEN --state INBOX`. Substitute the running loopback address and an owner-only file with the observe token. Confirm the grant and authorized routes first. A first poll starts at the current journal head. Use `--once` to prime the cursor. A gateway check uses the server's suggested interval. In one-shot mode respect `next_poll_ms`. Use `--sim-home PATH` instead of the URL and token for a dedicated simulation. Close other simulator sessions using that directory first.

A notes page groups up to 25 authorized wake, blind, summary and approval notices. It omits raw values and message text. If `gap` is true, take a fresh snapshot and leave missing history unknown. If `more` is true, check again after accepting the current delivery. After a disconnect, inspect pending and restart the same command. On token rotation review any old pending item, use a new inbox and take a fresh snapshot.

### Hand off to a local receiver

An owner can add `--receiver /absolute/program SHA256` to wait. Choose a reviewed executable in a trusted directory and pin its lowercase file digest. The owner protects the program, interpreter and dependencies. The receiver runs without a shell and gets one pending object on standard input. Only PATH and LANG are set. It has 15 seconds to queue the ID, then print exactly `{"accepted":"ID"}` with the actual ID and exit successfully. A matching reply clears the inbox. Other replies or a timeout leave the wake pending. The receiver must deduplicate retries, including after a crash between queueing and acknowledgement.

Only a separate run record can show that the host started a turn. If the host lacks a wake interface, have the agent check changes on its next turn. [Choose an agent profile](connect-any-mcp-client.md#choose-an-agent-profile)

### Run a turn on a wake

Use this route when the owner has a local program that can start a host turn and check how it ended. For a working example, run `uv run python examples/fleet/rehearse_turn.py` from `src/`. It runs a [read-only MCP client](../../examples/fleet/read_turn.py) against a temporary simulation. The client checks the revision and fresh advice. An unchanged poll starts no second turn. The example uses no model or account.

**Choose a new private inbox for this runner.** Reusing a queue inbox is a one-way migration. Reconcile any outstanding delivery with its original receiver first. The first successful `agent run` poll writes format 2 even when `--once` finds no wake. Older clients and the queue commands `wait`, `pending` and `ack` cannot use that inbox.

1. Install an owner-controlled wrapper at an absolute path. The executable must be a regular file of at most 16 MiB, owned by the calling account or root, without group or other write permission. Use the file itself instead of a symlink. Pin its SHA-256 digest as 64 lowercase hexadecimal characters. The pin covers only that file. Protect the interpreter, working directory, host configuration and dependencies separately. The wrapper runs as the caller, so use a dedicated account with appropriate permissions and spending limits.
2. Run `neuromast agent run --home SITE --state TURN_INBOX --runner /absolute/program SHA256 --once`. A first check can already see an alert. An idle check returns `receipt` as null. For a gateway, replace `--home SITE` with the loopback URL and token file options from the wait example.
3. Neuromast starts the wrapper directly with no arguments, sets only `PATH` and `LANG`, and sends one JSON wake on standard input. Use the wake ID as the host's deduplication key. Check current access, revision and freshness through MCP. Keep an independent record of the ID and the host result. Neuromast discards standard error.
4. Wait for the host to finish successfully. Print only `{"completed":"ID"}` with the matching ID on standard output and exit with code zero. Neuromast rejects output above 128 KiB and cleans up the wrapper's process group even on success. A queue acceptance is insufficient. A completed receipt records the wrapper's report. Check the host record separately for the actual turn and answer.

Without `--once`, the command waits for one wake. Use `--turns 3` to serve three turns, one at a time. It prints one JSON line per completion. The limit is 64 per invocation. The default `--timeout 120` bounds each runner in seconds. The wait for a wake can be indefinite. The default `--cooldown 30` sets a minimum pause between runs in the same invocation. A slower source takes precedence. A scheduler must respect `next_poll_ms`, limit restarts and enforce its own total budget.

### Resolve an uncertain turn

After an interruption, read `neuromast agent receipt --state TURN_INBOX`. This command reads one saved snapshot even while the runner is active. If the original process is still running, check again when it stops. Match the IDs before deciding what to do.

- The optional `staged_id` identifies a saved wake awaiting its first attempt. The accompanying `receipt` is null or belongs to an earlier turn. Resume `agent run` with the same source, inbox and reviewed runner. It handles the saved wake first.
- An `unconfirmed` receipt blocks further turns. Neuromast saves it before starting the wrapper. A timeout, invalid reply or interruption before completion can leave it in place. A runner can outlive a killed parent. Check that it has stopped, then compare the exact wake ID with the host log before using the table below.
- A `completed`, `owner_confirmed` or `abandoned` receipt means that ID is settled. The process may have saved the result before losing its terminal output. Do not repeat that turn.

| Host evidence | Owner action |
|---|---|
| Still running or unknown | Leave the inbox blocked. Preserve the local state and the host log. |
| Verified completion | Use `neuromast agent resolve --state TURN_INBOX ID owner_confirmed`. |
| The owner has decided to drop this delivery | Use `neuromast agent resolve --state TURN_INBOX ID abandoned`. This closes the wake without asserting success. |

Resolution records the decision and clears the wake together. It never reruns the program. Check any separate device command by its own receipt. Never start a second consumer to repeat an uncertain turn.

## Recover a lost reply

Reconnect to the same site. Ask `nm_fleet_history` for `receipt` equal to the original `if_state`, or run `neuromast fleet --home PATH history --receipt STATE_ID`. In Python, `FleetOutcomeUnknown` from `neuromast.errors` carries the original state ID. The CLI can print a receipt on stdout and exit with status `1` for `unknown`, `failed`, `cancelled` or `degraded`. Read the outcome before deciding what to do. A sampling stop has no receipt ID. For that action read `running` and the latest stop event. A gateway output request instead uses [its command ID](recover-from-a-lost-link.md).

| What you see | Next action |
|---|---|
| `ok` or `degraded` | Compare the receipt's action and revision to the request. Check current health and individual facts. |
| `failed` or `cancelled` | Check the active revision, the operation's event and any device changes already made. |
| `busy` or `in_progress` | Wait for the existing cycle. Read its receipt again. |
| `unknown` and no matching receipt | Check the site, retained event range and device state. An absent result cannot tell you that nothing ran. |
| `unconfirmed` in status | Leave sampling paused. The owner must inspect the devices locally. |

An interrupted watcher or a manual run without an `if_state` can also leave an unconfirmed operation. In a new `started` event, `result.operation` names the action and `result.operation_id` links it to its completion. For a request with `if_state`, this ID matches the receipt’s `operation`. A scheduled sample uses the ID to join its two events. A completed sample without `if_state` has no lasting receipt of its own.

If status shows an unconfirmed operation, inspect the board's boot file, held resources and model cache as relevant. After checking them, only the owner runs `neuromast fleet --home PATH acknowledge OPERATION` with the displayed operation ID. That records the inspection, keeps the original outcome unknown and leaves sampling disabled. Wait the full device cooldown after acknowledgment. Review the desired program again and deploy with its new state ID.

## Collect an operating record

Run `neuromast fleet --home PATH report REVISION` or send the revision as `report` to `nm_fleet_history`. With no revision the CLI uses the active one. The report reads the retained site events and shows activation attempts separately from later cycles. It counts model checks, fresh simulated and driver-reported samples, transitions to unknown, recoveries and sampling stops. A failed candidate never supplies new active readings.

The window covers up to 256 recent site events. A truncated window can omit the original deployment. Timing ranges cover measured work in that window. Step work includes waiting for a driver. The first step reading a board pays for the batch. A skipped dependent has no work time. A GPU allocation is a runtime report. For throughput or hardware qualification, record a separate witnessed bench session.

The report omits values, prompts, addresses, device IDs and executable paths. It includes step names, the revision and timing information. Review those before sharing. Keep the [bench record](../../examples/bench-sessions/record.md) separate.

[Tool reference](../reference/fleet.md) · [Program revisions](../concepts/program-revisions.md) · [All pages](../llms.txt)
