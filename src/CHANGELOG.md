# Changelog

Track changes to the Neuromast gateway, device contract and client.

## 0.5.0.dev3

### Before upgrading

Put equipment in a safe state and stop the services. Keep a private backup of the closed gateway, authority and fleet data together. Avoid running two versions against the same data.

- On first open, a [version 1 authority database](docs/guides/set-up-the-authority.md#restore-a-grant-or-upgrade-an-existing-authority) clears pending prompts and retires approvals it can no longer tie to a grant. Review approvals before resuming. A [rule without matching replay evidence](docs/guides/set-up-the-authority.md#restore-a-suspended-acting-rule) can suspend on its first tick.
- An [older pruned journal](docs/safety.md#journal-recovery-and-retention) can block new actions. Preserve the original history and reconcile uncertain commands before proceeding.
- For an existing fleet, [review interrupted operations](docs/guides/operate-a-site.md#upgrade-an-existing-site) before restarting the watcher.

Use a separate inbox per mode and source. Reusing a queue inbox for `agent run` is a one-way migration. Reconcile any outstanding wake with the original receiver first. Even an idle `run --once` poll writes format 2, which earlier clients and queue commands cannot use.

### Changes

- [Run a bounded turn](docs/guides/operate-a-site.md#run-a-turn-on-a-wake) with an owner-controlled, digest-pinned wrapper that reads a JSON wake on standard input and confirms completion by ID.
- [Recover an interrupted turn](docs/guides/operate-a-site.md#resolve-an-uncertain-turn) with `agent receipt`. The optional `staged_id` identifies a saved wake awaiting its first attempt. An `unconfirmed` attempt blocks further turns until local inspection.
- Inspect the [hardware checks](docs/guides/edge-fleet.md#read-the-preflight-result) for each program before deployment. Trace unavailable inputs to affected steps and identify checks that need a physical witness.
- Separate cycle reservation, device work and publication. A concurrent stop can still cancel the result at the last permission check.

## 0.5.0.dev2

- [Print agent settings and test a connection](docs/guides/connect-any-mcp-client.md#choose-an-agent-profile) using an isolated Python process. Rehearse a lost wake in a temporary fleet.
- [Resume a wake](docs/guides/operate-a-site.md#wake-an-agent) across restarts. Check freshness transitions or authorized gateway notes. Keep a private checkpoint until a host accepts the delivery.
- Load optional runtime components on demand. Reuse static tool schemas while checking access on every listing. Read only enough visible notes to form a page. Opening an older gateway creates an index for note delivery.

## 0.5.0.dev1

This development build includes the edge fleet. Install it from the verified checkout or wheel. [Read the upgrade steps](docs/guides/operate-a-site.md#upgrade-an-existing-site) before opening an older site.

- Inspect interrupted deployments, rollbacks and samples on upgrade. Review each unresolved operation locally before sampling again.
- List packaged recipe guides and inspect visible calibrations from the gateway. Check a stop by its receipt. Use the local stop immediately if safety depends on an output being off.
- Keep model checks consistent with declared sensor units and ADC counts. Replan when the check or prompt changes.
- Expire observations and evidence across a detected clock correction. Keep delayed samples in order.
- [Commission a station](docs/guides/commission-a-site.md) from selected local inputs. Check the ESP32 firmware variant, hardware ID and pin choices before running a sampler. Earlier ESP32 inventories default to the original ESP32. Set the correct variant and review the new revision before deploying.
- Start an approved local Ollama executable for one cycle. Check the executable, model digest and optional GPU allocation, then stop the managed service.
- Use a [single MCP connection](docs/guides/operate-a-site.md) for the gateway and an optional fleet. Stage changes with proposal-only access. Guard deployments with the reviewed state, retrieve lost receipts and inspect retained cycle counts without exporting values.
- Verify retained gateway history on recovery. A damaged journal blocks new requests while keeping authorized stops available. Require fresh local supervision when an interrupted hold recovers.
- Keep malformed stdio messages and ordinary startup failures from hanging the session or revealing private exception text.
- Program a [local edge fleet](docs/guides/edge-fleet.md) through the CLI or stdio MCP. Stage reviewed programs, run known-answer model checks and keep an active and previous revision.
- Sample dedicated MicroPython boards, existing gateway inputs and Linux counters. Run portable classifiers, local Ollama models and registered adapters.
- Run a [Zero 2 W sensor station](docs/guides/pi-zero-2w.md), sample named GPIO inputs and share selected facts between hosts over SSH.
- See current health, missing readings and the next sample time. Pause after a backward clock change and resume after synchronization.

## 0.5.0.dev0

- Read simulated sensor values with their source, age and measurement type over MCP.
- Replay a watch over recorded readings before arming it.
- Preview a device request and inspect its limits, receipt and outcome.
- Use the Python client, Pico and ESP32 firmware, or a local edge worker to develop an integration.

[Examples](docs/samples.md) · [Hardware status](docs/status.md)
