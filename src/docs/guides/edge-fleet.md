# Program an edge fleet

Let an agent combine Pico and ESP32 sensor readings with a model on a Jetson or another Linux host.

Each site runs on one host. A second site can share selected results over SSH. Give it an inventory of devices you own. An agent writes a JSON program using those devices, sees exactly which operations it would perform and can deploy a revision after local review. You can run the same program once, leave it running between conversations or return to a previous revision.

Already on your hardware? Use [Set up a site without writing JSON](commission-a-site.md) to preview the host and choose inputs. For client access, continuous sampling and lost replies, see [Operate a site](operate-a-site.md).

## Run the mixed example

From `src/`, use Python 3.11 or later and `uv sync --locked`. Run `uv run neuromast fleet demo` for the full result or `uv run python examples/fleet/agent.py` for a short [MCP session](../../examples/fleet/agent.py). Both create a temporary installation, run a local classifier on simulated readings and remove the installation on exit. The agent session also stops the deployment.

<!-- include: examples/fleet/output.txt -->
```text
Registered devices edge, pot, room
raw 27800.0 measured simulated
warmth 26.0 measured simulated
dry_index 98.0 computed simulated
advice inspect_pot inferred simulated
Simulated fleet sampling stopped.
```

The [demo inventory](../../neuromast/fleet/demo-site.json) supplies the test inputs. Here is the entire agent program.

<!-- include: neuromast/fleet/demo-program.json -->
```json
{
  "version": 1,
  "name": "window_box",
  "interval_s": 30,
  "steps": {
    "raw": {"op": "read", "device": "pot", "channel": "soil"},
    "warmth": {"op": "read", "device": "room", "channel": "temperature"},
    "dry_index": {"op": "scale", "source": "raw", "factor": 0.01, "offset": -180, "unit": "%"},
    "advice": {
      "op": "classify",
      "device": "edge",
      "inputs": ["dry_index", "warmth"],
      "weights": [1, 0.5],
      "bias": -100,
      "positive": "inspect_pot",
      "negative": "no_change"
    }
  }
}
```

The classifier adds the dry index to half the temperature, then subtracts 100. A result of zero or more selects `inspect_pot`. These are teaching values. The index can go outside 0 to 100. Check dry, wet and disconnected readings on the actual probe before using an index or fitting weights.

Replay uses the program's **step names**. This demo calls its temperature step `warmth`. The bench and Jetson programs below call the same reading `temperature`.

## Choose your equipment

The files below are templates. Use the same plan, review and deploy commands for each installation. Put each site in its own private home.

| Equipment | Inventory and program | What runs |
|---|---|---|
| Jetson, Pico and ESP32 | [Jetson inventory](../../examples/fleet/jetson-site.json) · [Combined program](../../examples/fleet/jetson-program.json) | Both serial samplers, host memory, a linear classifier and a pinned local language model |
| Raspberry Pi Zero 2 W | [Standalone, GPIO, Pico and Jetson setups](pi-zero-2w.md) | Run a station locally and share named readings with another host |
| Two boards without a language model | [Bench inventory](../../examples/fleet/bench-site.json) · [Bench program](../../examples/fleet/bench-program.json) | The same acquisition and classification without Ollama |
| PicoBricks with SHTC3 | [Carrier inventory](../../examples/fleet/picobricks-site.json) · [Carrier program](../../examples/fleet/picobricks-program.json) | Button, knob, light, temperature and humidity on a single Pico |
| Local model alone | [Model inventory](../../examples/fleet/model-site.json) · [Model program](../../examples/fleet/model-program.json) | Local inference on simulated sensor inputs |
| Linux 1-Wire probe | [DS18B20 adapter](../../examples/fleet/onewire.py) · [Probe program](../../examples/fleet/onewire-program.json) | A registered executable reads a sensor through the kernel driver |

## Connect an agent

For a persistent sandbox run `.venv/bin/neuromast fleet --home ~/.neuromast/fleet-demo init --demo`. This stages the example without starting it. Run `.venv/bin/neuromast fleet --home ~/.neuromast/fleet-demo config codex --access operate` to print a local client entry. For manual setup use the following [Codex configuration](../../examples/fleet/codex.toml), with both paths replaced. Use the full path of the demo directory for the second one.

<!-- include: examples/fleet/codex.toml -->
```toml
[mcp_servers.neuromast_fleet]
command = "/absolute/path/to/neuromast/src/.venv/bin/neuromast"
args = ["fleet", "--home", "/absolute/path/to/fleet-home", "serve", "--operate"]
startup_timeout_sec = 30
tool_timeout_sec = 900
```

For a read-only session remove `--operate`. Use `--propose` in its place to allow staging, preflight and rehearsal. See [connection choices](operate-a-site.md#choose-the-connection) to add a watcher or connect a gateway and a fleet over the same process. A client on a different computer can run the same server over an owner-configured SSH stdio connection to the Jetson. Restrict the account to the fixed server command. Keep Ollama and the gateway on loopback.

Try asking your agent **“List the registered inputs. Read soil and temperature together, estimate the dry index and tell me when the pot needs inspection. Show me your plan before deploying. Report the source and age of each value.”**

The [generated MCP reference](../reference/fleet.md) lists enabled operations and every argument. Start with `nm_fleet_inventory` and `nm_fleet_status`. Keep the `state_id` from the review as `if_state` for a deployment, and use the latest state ID for a new sample or rollback. Compare the receipt to the intended revision before reporting success.

Read-only sessions expose inventory, review, status and history. Fleet tools share one site's visibility. Use a separate private home for each trust boundary. The fleet MCP process runs under a trusted local account. An agent with shell or filesystem access to that account could approve its own work. Give an untrusted agent only the MCP connection.

## Plan and approve

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/edge-deployment-dark.svg">
  <img src="../figures/edge-deployment-light.svg" alt="A revision goes live only after a fresh first cycle. The agent plans and checks the program, the owner approves that revision locally, and deployment tests it before switching. A failed test leaves the active revision in place.">
</picture>

Run the remaining commands on the edge host from `src/`. The commands use `~/.neuromast/fleet`. For independent installations, place `--home PATH` immediately after `fleet` in **every** command. Use a new private directory for each exercise.

1. On an edge host use `uv sync --locked --no-dev`. Add `--extra boards` for MicroPython USB and `--extra gpio` for Linux GPIO. For both, run `uv sync --locked --no-dev --extra boards --extra gpio`. Repeat the required extras on every sync. Use `.venv/bin/neuromast` directly to avoid changing the environment. Run `.venv/bin/neuromast fleet discover` to list candidate serial names without opening them.
2. Choose the board or model example below. Edit your own copy of the inventory. Run `.venv/bin/neuromast fleet init --site site.json`. The owner copy is now in the fleet home with mode 600. Initialization refuses an existing site file.
3. The agent can call the plan tool, or run `.venv/bin/neuromast fleet plan program.json`. Copy the full `sha256:` revision from the result. Planning stores the program and performs no device I/O. Run `.venv/bin/neuromast fleet preflight REVISION`. It checks the named dependencies and queries local model tags. It never opens a serial port, executes a worker or downloads weights. If the result says `resolve_checks`, fix the listed dependencies. A changed inventory needs a new plan.
4. If the plan says `owner_review`, the **owner** runs `.venv/bin/neuromast fleet review REVISION`. Check pin use, serial identities, generated source, model pins, data going into each step, interval and any downloads or boot file writes. Only then run `.venv/bin/neuromast fleet approve REVISION` locally. Never give the agent this command as a tool.
5. After approval, repeat `fleet review REVISION`. Check that the changes are still the ones you reviewed. Save its `state_id` as `STATE`. The agent can deploy that revision with `if_state`, or you can run `.venv/bin/neuromast fleet deploy REVISION --if-state STATE`. It prepares the models, runs the supplied checks, prepares any resident boards, then executes the graph once. Every output must be fresh before the active slot changes. A deploy of the active revision with the current state ID returns `already_active` without taking a sample or creating a receipt. An exact repeat of a successful deploy with its original `if_state` returns `recorded` and the earlier receipt. If the reply was lost, [look up that receipt](operate-a-site.md#recover-a-lost-reply).
6. Check `.venv/bin/neuromast fleet status`. For another sample after cooldown, confirm the active revision and save its current state ID. Use `.venv/bin/neuromast fleet run REVISION --if-state STATE` with that new ID. Start `.venv/bin/neuromast fleet watch` in a separate process for continued operation.

The inventory, program, compiler version and operations bind the approval to this site. Changing the inventory requires a new plan. An isolated demo inventory can run fixtures with local arithmetic or a portable classifier without approval. A program that reads live Linux counters needs approval. The owner can preview host counters locally with `fleet commission` before choosing a program. Use `fleet revoke REVISION` locally to withdraw permission.

## Read the preflight result

`fleet preflight REVISION` and `nm_fleet_preflight` return the same `readiness` object. Start with `checks` to find the cause of a failure, then use `readiness.blocked_steps` to see which steps depend on it. In the [two-site example](pi-zero-2w.md#let-the-jetson-read-one-pi-value), missing local SSH configuration affects `dry_index`, `advice` and `summary`. The ESP32 temperature and humidity steps are independent. Preflight leaves the link untested. Activation still requires a fresh first cycle for the whole program.

- `devices` groups the steps by public device name. Use each device's `owner_checks` to plan the [board checks](add-a-sensor-board.md#dedicated-usb-inputs), [Pi input checks](pi-zero-2w.md#read-a-digital-input-directly) or [model trial](#deploy-a-local-model). A GPIO step also appears under its host. A failed GPIO prerequisite affects its inputs and their dependants. A failed site clock check blocks every step.
- `fixture_dependent_steps` traces simulated inputs through calculations and model calls. For a gateway or peer, check the actual reading's `simulated` flag after sampling. An empty list cannot establish physical origin.
- `physical_verification` always says `requires_separate_witness`. Keep the owner's [operating record](operate-a-site.md#collect-an-operating-record) alongside the observations from the bench.

For each model that preflight inspects, read `model_state` in its `checks` entry. A failed managed runtime check can prevent inspection altogether.

| Model state | What the owner can conclude |
|---|---|
| `digest_matched` | The local service reported the expected digest. |
| `manifest_matched` | The cached manifest matched. The weights still need a loading test. |
| `missing` | The model was absent from the checked inventory. With `allow_pull`, `ok` can be true when activating a new or stopped revision. |
| `digest_mismatch` | The digest differs from the registered pin. Verify the model and review the binding before proceeding. |
| `unknown` | The inventory or cache could not be checked. Resolve the reported problem and repeat preflight. |

If the model disappears from a running revision, restore the pinned model locally and repeat preflight. Sampling never downloads weights. Deploying the running revision again returns `already_active` and skips model preparation.

Preflight leaves inference, memory use, timing and GPU allocation unverified.

## Combine both boards and a Jetson

Use the Jetson inventory and combined program above. Check the USB wiring and model prerequisites below before approving anything. The example uses temporary samplers and expects cached weights. It keeps the measurements and local classifier separate from the generated label.

From `src/`, try this offline rehearsal in a fresh home. You can do it before attaching any hardware. The unedited inventory contains placeholder ports and identities. For a live installation use a separate home with your verified inventory.

<!-- include: docs/_snippets/fleet_plan.sh -->
```sh
FLEET_HOME="$(mktemp -d)"
.venv/bin/neuromast fleet --home "$FLEET_HOME" init --site examples/fleet/jetson-site.json
.venv/bin/neuromast fleet --home "$FLEET_HOME" plan examples/fleet/jetson-program.json
```

Use the full revision printed by the second command in place of `REVISION`.

<!-- include: docs/_snippets/fleet_replay.sh -->
```sh
.venv/bin/neuromast fleet --home "$FLEET_HOME" replay REVISION examples/fleet/bench-readings.json
```

The scripted median is 27800. The classifier combines the resulting dry index of 98 with 26 °C and returns `inspect_pot`. Replay leaves `summary` unknown. Only an approved deployment runs the two model checks and generates the final label. A missing soil value should invalidate both recommendations while leaving humidity, temperature and host memory available.

## Program dedicated USB boards

Start with [bench-site.json](../../examples/fleet/bench-site.json) and [bench-program.json](../../examples/fleet/bench-program.json). The example host is a Jetson. Use `linux` on a different Linux host. The example uses an ESP32-C3. Its pins and all board identities are **unverified placeholders**. Consult the [pin and firmware table](add-a-sensor-board.md#dedicated-usb-inputs) before picking a board. Use dedicated sensor boards running the appropriate MicroPython image. Disconnect loads and check voltage levels, the exact ESP32 variant, reserved pins and external pull resistors. Use a DHT22 module intended for 3.3 V logic. Verify every pin against the carrier.

Before connecting a board, run `fleet replay REVISION examples/fleet/bench-readings.json` on the staged bench plan. Change `raw` to `null` in a copy of the [scripted readings](../../examples/fleet/bench-readings.json) and replay it. The temperature remains available and the advice becomes unknown. Replay never opens a device, calls Ollama or starts an adapter.

On an idle board, `.venv/bin/neuromast fleet identify --port /dev/ttyACM0` interrupts the REPL and reads the hardware UID. Replace the example UID and port for each board. Prefer stable names under `/dev/serial/by-id/`. Never use the REPL driver on a paired controller, a live output board or a port in use by another service. The hardware UID helps catch a port mix-up. It provides no authentication.

- **RAM** is the default. Each cycle interrupts the REPL and loads a generated sampler into RAM. All reads for one board share a batch. The program checks the platform, ESP32 firmware variant where applicable and hardware UID before touching pins.
- **Resident** is an explicit inventory choice. Set `deployment` to `resident` only on a dedicated board with a backed-up filesystem. Approved deployment checks identity, stages and verifies the boot sampler, creates `main.py` if absent, and resets the board. It accepts only an identical existing file. A different entry point or an interrupted staging file requires local inspection. On boot the sampler waits for USB requests at 115200 baud. The host matches each reply to its current request. The profile fixes the available channels. Changing those channels requires local recommissioning.

Use `adc` for a 16-bit count, optionally with an odd `samples` value from 1 to 9 for the median. A calibrated `open_max` in the inventory marks counts at or below it as disconnected. A floating wire can give plausible values. Use `digital` for a boolean input or `dht22` for temperature and humidity. Temperature and humidity share a measurement. Leave at least two seconds between batches.

For a later PicoBricks carrier with an SHTC3, check the [recorded pin map](../status.md#first-real-board-session) against the actual board. The carrier example uses GP4 for SDA and GP5 for SCL. Its `shtc3` channel uses MicroPython SoftI2C, talks only to address `0x70` and checks each word independently. It never scans the bus. The unresolved soil socket and all outputs are omitted. Try the [scripted carrier readings](../../examples/fleet/picobricks-readings.json) before a live session.

## Deploy a local model

For a supervised local runtime that starts and stops with each cycle, follow [Run a model without a standing service](commission-a-site.md#run-a-model-without-a-standing-service). For an existing service use [model-site.json](../../examples/fleet/model-site.json) and [model-program.json](../../examples/fleet/model-program.json) in a fresh home. This exercise uses two simulated sensor inputs and a real local model. For live sensors, use the combined Jetson example above and map the inputs to calibrated channels.

- Install a compatible [Ollama runtime](https://docs.ollama.com/linux) on the host first. On a Jetson check JetPack support and available unified memory. Start the daemon with cloud features disabled and keep it on loopback. Check `.venv/bin/neuromast fleet models` for installed tags and digests. The generated fact includes `gpu_bytes` from the daemon for the pinned model. Zero means no reported GPU allocation and null means unverified. Set `require_gpu` to true on a model to reject a result without a positive allocation. Cross-check with `ollama ps`. A positive allocation can include a split CPU and GPU workload. It cannot establish exclusive GPU execution or performance.
- The example pins Qwen2.5 1.5B. Verify its licence, available storage and full manifest digest. The inventory defaults to offline use. Set `allow_pull` to `true` **before planning** if the owner wants the daemon to download that missing tag at deployment. The agent cannot supply a URL or request a different tag. A changed digest blocks the run. A failed deployment may leave downloaded weights in Ollama's cache.
- The example asks for one of two labels. Both known-answer checks must pass before activation. For free text, omit `choices` and `checks`. Text remains advisory. The gateway never treats these results as physical commands. The local runtime receives only the selected inputs. Review any sensitive sensor data and the local daemon's logging policy.

Review `verify_and_generate` in the plan. Where the input type declares a unit, `check_units` supplies the same unit to the model during checks and live sampling. `check_adc_counts` identifies integer ADC inputs. A changed check changes the revision and needs a new review. For a direct gateway or peer input, `live_only_units` lists the names whose units arrive with the live reading. The scripted checks use those scalars without a unit. Inspect a real sample before relying on the label.

For the combined example, a separate threshold first produces the advice. The model maps `inspect_pot` to `inspect` and `no_change` to `wait`. Check both labels with the sensor units shown in the plan. If the model cannot reproduce them, the deployment fails. Review the instructions and the failed check before staging a new revision. Keep the expected answers fixed.

If you see `gpu_allocation_unconfirmed`, check the pinned model in `ollama ps` and inspect the daemon's JetPack and GPU configuration. Neuromast requires one unambiguous allocation for that exact model when `require_gpu` is enabled. Conflicting records cannot satisfy this requirement. A missing or incomplete model reply leaves the affected result unknown.

## Write another program

Use `fleet schema site` and `fleet schema program` for JSON schemas. Step names are lowercase identifiers up to 32 characters. References can point forward. The compiler orders dependencies, rejects cycles and checks the registered capabilities before deployment.

| Operation | Inputs | Result |
|---|---|---|
| `read` | Device and channel, with optional ADC samples or a DHT22 or SHTC3 metric | One scalar from a board, fixture, host, GPIO, gateway or peer |
| `scale` | Source, factor, optional offset and unit | Source times factor plus offset |
| `dry_index` | Source with an integer ADC count, distinct `wet` and `dry` counts from 0 to 65535 | 100 × (count − wet) / (dry − wet), without clipping |
| `threshold` | Source, `above` or `below`, and value | Strict comparison |
| `classify` | Host, ordered inputs, weights, bias and two labels | Positive at a nonnegative margin |
| `generate` | Host, registered model, instruction and selected inputs | Text or a locally validated choice |
| `invoke` | Registered adapter and named inputs | A typed scalar |

A host exposes `memory_available_mib`, `uptime_s`, `load_1m` and `cpu_temperature_c`. A missing counter reports unknown. The `jetson` and `pi_zero_2w` profiles require a matching device tree. For Linux digital inputs or a second site, see [GPIO and peer setup](pi-zero-2w.md).

To read an existing Neuromast installation, configure a `gateway` device with its loopback HTTP port, absolute private read-token path in `token_file` and `producers` mapping short names to exact producers from `nm_observe`. The fleet accepts fresh scalar readings and preserves their source, expiry and simulated flag. Use the [gateway](connect-any-mcp-client.md) for paired devices, watches and bounded output requests.

For another board or accelerator, install a trusted read-only executable as an `adapter`. Register its absolute path, SHA-256 digest prefixed by `sha256:`, input count, output type and fact kind. It runs once per invocation with no command arguments, a minimal environment, a timeout and a 128 KiB output limit. Read one JSON object with `version` set to 1 and `inputs` holding a name-to-value object on stdin. Write only a JSON object with one `value` field on stdout. Pin and protect the executable and its dependencies. The worker runs with the fleet account's permissions. Use a separate sandbox for untrusted code. Physical effects belong behind the [device contract](../safety.md).

## Add another sensor through an adapter

The [1-Wire example](../../examples/fleet/onewire.py) expects a DS18B20 already registered by Linux under `/sys/bus/w1/devices/`. Check that the intended probe has a readable `temperature` file in millidegrees Celsius. Copy the example to a permanent owner-controlled directory and set `SENSOR` to that probe’s exact directory name. Keep the executable and parent directory outside the agent’s write access.

For a combined site, mark the file executable, inspect the source and check its final SHA-256. Set `WORKER` to its absolute path and `SHA256` to the verified digest. Add `--sensor celsius "$WORKER" "$SHA256" number Cel --above celsius 25` to [commission](commission-a-site.md#select-the-inputs). This checks the file without starting it. Replay can supply a scripted scalar or null for a measured adapter with no inputs. Leave it out to skip that step. A worker that takes inputs or returns an inference cannot supply a substitute result during replay.

For a site with the probe alone, run the following commands in the directory containing the reviewed driver. Choose an unused output filename.

<!-- include: docs/_snippets/fleet_onewire.sh -->
```sh
chmod 700 onewire.py
./onewire.py --registration > probe-site.json
```

Review the generated path and digest, initialize a fresh site with this inventory, and plan [onewire-program.json](../../examples/fleet/onewire-program.json). With the approved revision running, a reading of 26005 millidegrees produces 26.005 °C and a true `warm` flag. If the conversion is missing, both facts become unknown. This threshold is an example. A plausible value alone cannot establish sensor health. When the driver or sensor ID changes, regenerate the registration and review a new plan.

## Keep it running and recover

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/edge-freshness-dark.svg">
  <img src="../figures/edge-freshness-light.svg" alt="When the Pi link fails, room readings still update. The dry index, advice and model summary become unknown. ESP32 temperature and humidity and Jetson memory stay available. History preserves earlier results.">
</picture>

`running` means the deployment should keep sampling. `watching` means a supervisor holds the site lock. `busy` means a cycle is in progress. The supervisor waits the requested interval after the previous result and follows later revisions. For Linux, adapt the [user service](../../examples/fleet/neuromast-fleet.service) to the installed paths and account. The unit sends warnings to the journal and discards stdout to keep readings out of the system log.

Run `fleet show` for readings and `fleet report` for the retained cycle counts, losses and timing ranges. Check `health` for the current state. It is `idle` before the first activation, `stopped` after a stop or revocation, and `blocked` if the host clock or inventory prevents sampling. A running program with fresh results is `healthy`. An expired reading can turn it `degraded` even when `last.outcome` was `ok`. Look in `issues` for the reason each step is unknown. A healthy manual run needs a supervisor for continuous monitoring.

The watcher uses the same `next_sample_at` time shown in status. A null time means there is no pending automatic sample or a cycle is in progress. When a manual run is available, `cooldown_ms` gives the remaining wait before it can start. Choose a maximum age longer than the sample interval plus expected processing time if the readings should remain usable between cycles.

- A reboot can leave the clock behind the last recorded sample or device access. When `clock_ready` is false, synchronize the host clock. The supervisor pauses, cached readings become unknown and device cooldowns remain in force. A healthy watcher resumes on schedule after synchronization. The old readings stay unknown until a new sample arrives.
- After a lost reply, [read the original receipt](operate-a-site.md#recover-a-lost-reply). An `unconfirmed` attempt pauses sampling until local inspection. This also applies to an interrupted watcher or a manual sample without an ID. Repeating an exact tracked request with its original `if_state` performs no additional work.
- A failed input invalidates its dependants. Other branches still run. The default maximum age is 60 seconds, limited further by input expiry. Current status clears expired values. A `last_valid` entry always belongs to history. History keeps the original results and includes up to 256 recent events.
- Review the previous revision and its diff against the current deployment. Use `fleet rollback REVISION --if-state STATE` with that previous revision and the state ID from this review to retest and switch back. This restores the host program. It leaves model caches and installed boot samplers in place.
- Use `fleet stop` to disable future cycles. An in-flight driver call can finish before the cancellation is observed. Stop does not cut power, reset a board, unload cached weights or stop a physical output. Use the device's local stop for equipment.

[Deployment evidence](../status.md) · [CLI reference](../reference/cli.md) · [All pages](../llms.txt)
