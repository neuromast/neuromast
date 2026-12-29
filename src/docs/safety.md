# Safety

See what stops an output, what enforces each limit and who approves, in this build.

**Status.** The safety paths below ran against simulated equipment. The physical stop, cutoff and hardware limits await owner commissioning. [Build status](status.md)

## Scope of fleet approvals

[Edge fleet programs](guides/edge-fleet.md) can interrupt MicroPython, install a reviewed sensor-only boot file on an opted-in board, run pinned local adapters and ask Ollama to download or load models. A registered GPIO input can claim an unused line for a sample. An approved peer can read selected facts over SSH from another host. Keep the SSH configuration and the dedicated, restricted key with the owner. Deployment permissions live in a private fleet home. Give agents only the MCP tools. A shell in the owner's account has the owner's powers. These permissions do not authorize actuators. The controls below apply to gateway actions.

## Four safety requirements

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/safety-four-dark.svg">
  <img src="figures/safety-four-light.svg" alt="The LED stop lives in the circuit, the limits in the Pico, approval at the console: on the Pico LED sample, stop contact A opens the LED current without firmware, the Pico ends each pulse on its own clock and enforces the owner's caps, and the owner approves a routine's digest at the console; the agent holds no key." width="720">
</picture>

*Four safeguards protect the LED circuit. Each card connects to the part that enforces it. The example uses scripted limits and simulated equipment.*

The scripted design calls for four controls wherever hardware acts on model output.

1. **A local stop that works without the network.**
2. **A safe state when the agent or the model provider is lost.**
3. **Limits on anything hazardous, enforced by the device or an independent controller.** Model output never sets them.
4. **Local approval before an agent-written routine runs.**

| Who | Holds | Decides |
|---|---|---|
| Agent | No device key | Reads permitted facts and asks for effects within its grant. It cannot approve, raise a limit or reset a stop. |
| Gateway and MCP server | The link key only | Checks each request against the grant, limits and current state, then relays the admission. |
| Authority service, in its own OS account | Device keys, grants and approvals | Signs one admission at a time, when the gateway asks. |
| Owner, at the local console | A fingerprint or security key (WebAuthn) | Sets limits, issues grants and approves exact routine digests. |
| Device firmware or instrument controller | Its own limits and local stop | Enforces its limits and ends effects on its own clock. The stop is reset by hand. |

No agent tool can approve, and no message can raise a device limit. Simulated only.

## Where each control is enforced

The owner approves locally. The authority signs an admission and the gateway relays it. The device enforces its limits independently. [Who holds what](concepts/who-holds-what.md)

### Local stop

A stop latches on the node, and only a reset at the device clears it.

- The simulated node latches a stop, ends holds and pulses, and keeps the latch until a local reset: `tests/test_node.py::test_stop_ends_a_hold_and_a_pulse` and `tests/test_node.py::test_a_repeated_local_stop_and_reset`.
- The gateway sends a stop ahead of an unsettled command and of queued work, and still sends it when its journal has failed: `tests/gateway/test_executor.py::test_a_stop_goes_ahead_of_an_unsettled_command_and_latches`, `tests/test_wiring.py::test_a_stop_goes_ahead_of_a_stalled_read_on_the_gateway_thread` and `tests/gateway/test_executor.py::test_a_stop_still_reaches_the_device_when_the_journal_has_failed`.
- A paired serial node can receive an MCP stop from an authenticated principal using the gateway's last confirmed grant. The gateway enforces expiry and applies revocations when its snapshot refreshes. In simulation the stop reaches the node and latches without the authority service. `tests/gateway/test_routines.py::test_mcp_stop_reaches_the_node_during_a_full_authority_outage`.
- A fenced output refuses new writes, but never a stop: `tests/gateway/test_executor.py::test_an_unknown_pulse_fences_its_output_until_settled_but_never_a_stop`.
- The [stop-latches story](../examples/stories/stop-latches/README.md) shows it over MCP.
- On the Pico, the design puts a latching physical stop in series with each load, so it cuts power without USB or firmware. This is scripted only. No board has run it.

### Journal recovery and retention

At startup the gateway verifies the journal before it restores facts, commands or rules. It checks the first retained revision, consecutive revisions, links and signatures. It checks again when SQLite reports a commit from another connection.

A `journal_integrity` refusal means verification failed. The gateway stops using the journal and blocks new actions. An authorized stop still goes to the device. A result with `rcpt:none` has no stored receipt. Check `next` in `nm_describe` for guidance.

Retention preserves command and routine execution records. When it removes only observations, sample gaps and scheduled status timers, the gateway signs a checkpoint for the first retained entry. Removing a timer starts a new reporting interval. A verified checkpoint keeps ordinary operation available. A readable older journal can lack that proof. In that case `journal_retention` blocks new actions because earlier commands may be missing. A missing command then reads as `unknown` with a gap. Pruning it again cannot establish what happened.

Preserve the original database. Have the owner check the journal key, recover verified history and reconcile outstanding commands before restarting. A valid older copy can still pass local verification. Detecting a rollback to that copy requires a separate trusted record of the latest revision. [Simulated journal recovery tests](../tests/gateway/test_journal_recovery.py)

### Limits

The device or an independent controller enforces every limit. No message raises one.

- Before any effect, the node checks names, units, values, durations, budgets and interlocks: `tests/test_node.py::test_the_sheet_refuses` and `tests/test_node.py::test_an_open_interlock_ends_a_hold`.
- The gateway checks grant bounds before dispatch: `tests/gateway/test_executor.py::test_an_overlong_pulse_is_refused_with_its_bound_and_the_dry_run_shows_it`. The authority service checks grants, approvals, liveness and totals against its own records.
- The gateway checks liveness before units and bounds. An authority service under its own account must sign a live agent pulse. The shared-account simulator therefore refuses a live pulse before checking its bound. A dry run can still report the bound. `tests/gateway/test_executor.py::test_under_a_shared_account_the_liveness_check_answers_a_live_request_before_its_bound`.
- A rule input takes facts only from its approved producer: `tests/gateway/test_rules.py::test_a_fact_from_another_producer_never_feeds_a_rule_live_or_in_replay`.
- A bound refusal names the enforcer, field, value and bound. The [over-long-pulse story](../examples/stories/over-long-pulse/README.md) shows one.
- If a write reply is lost, the gateway reads the command ID back without resending the write. If readback cannot settle it, the result stays `unknown`. `tests/gateway/test_executor.py::test_a_lost_reply_is_settled_by_reading_the_cmd_and_never_resent` and `tests/gateway/test_executor.py::test_a_reply_lost_for_good_is_unknown_and_its_retry_starts_nothing`.
- Text in a reading is data. It changes nothing an agent may do: `tests/gateway/test_executor.py::test_an_instruction_in_a_reading_changes_nothing_permitted`.
- No acting rule on an injurious output is approved. One on a damaging output needs a guard or the instrument's own controller as its enforcer, a completed shadow period, and measured evidence on each firing path or an interlock: `tests/gateway/test_authority.py::test_injurious_acting_rules_are_refused_even_with_qualifying_evidence`, `tests/gateway/test_authority.py::test_damaging_rule_cannot_be_approved_without_shadow` and `tests/gateway/test_authority.py::test_damaging_rule_needs_measured_evidence_on_each_firing_path_or_an_interlock`.
- A revoked grant signs nothing new, and its revocation stays pending until every lease it signed has ended, renewals included: `tests/gateway/test_authority.py::test_revocation_stays_pending_until_an_outstanding_lease_is_dead` and `tests/gateway/test_authority.py::test_a_same_revision_challenge_cannot_end_a_renewed_lease`.

### Approval

Only the owner approves, in person, at the console. No agent tool can reach it.

- The console requires the owner's client certificate on loopback and checks its origin. The simulated access test is `tests/gateway/test_console.py::test_plain_loopback_cannot_read_console_records`.
- An approval needs WebAuthn user verification; a browser session alone approves nothing: `tests/gateway/test_console.py::test_a_gesture_without_user_verification_approves_nothing` and `tests/gateway/test_console.py::test_a_browser_session_alone_approves_nothing`.
- No tool offers an approval action, and the authority service's interface offers no way to approve: `tests/mcp/test_mcp_results.py::test_no_tool_offers_an_approval_action` and `tests/gateway/test_authority.py::test_the_authority_interface_offers_no_way_to_approve`.
- An approval binds one exact digest. An edited rule inherits no approval: `tests/gateway/test_objectives.py::test_an_edited_acting_rule_inherits_no_approval`.
- Revoking a grant retires that principal's window, rule, routine and artifact approvals. It clears pending reviews and invalidates supervision gestures and outstanding challenges. A replacement grant needs a higher revision and fresh approval, even if the terms are identical. [Upgrade and recovery](guides/set-up-the-authority.md#restore-a-grant-or-upgrade-an-existing-authority) · [Simulated grant restoration tests](../tests/gateway/test_grant_restoration.py)
- For an acting rule with any measured input and an effect away from safety, the owner must review a successful replay before approval. An unknown direction or an operation that needs a future reading counts as away. Only a qualified instrument operation with an unconditional installed direction of `towards` gets the direction exception. A rule with no measured inputs still needs the owner's approval of its digest.
- The gateway replays journalled facts with outputs inhibited. Each measured input needs a usable sample from its pinned producer and calibration. A replay that exceeds the rule's daily starts or direct write on-time fails. The signer checks live budgets separately at each admission. An empty history cannot pass. A sample with zero firings can pass, so inspect whether the history covers the operating conditions you care about.
- The owner gesture binds the report and the exact signed journal entry. The authority keeps this review beside the approval and checks it again before signing. The gateway compares the entry against its own verified history before arming and after restart. Earlier approvals with no review cannot authorize a measured effect away from safety. [Restore a suspended rule](guides/set-up-the-authority.md#restore-a-suspended-acting-rule) · [Simulated replay tests](../tests/gateway/test_acting_replay.py)
- For acting rules, the gateway includes the current calibration ID for each calibrated input in the digest the owner reviews. This covers raw readings, derived values and trends. A changed or voided calibration suspends affected rules, including proposals still awaiting review. A new fit needs a new proposal, the applicable replay, a fresh console approval and a full condition hold. The gateway checks the cooldown against the previous firing. [Simulated recalibration tests](../tests/gateway/test_recalibration_pending.py)

### Keys

Device keys live only in the authority service. The MCP server's process holds the link key alone.

- Only the authority and console modules import device keys: `tests/gateway/test_authority.py::test_only_the_authority_and_console_modules_import_device_keys`.
- The server process imports no key derivation: `tests/test_wiring.py::test_the_server_process_imports_no_key_derivation`.

## Loss of the agent or the provider

Outputs return to their safe state when their lease expires. Direct agent requests on host-asserted routes need fresh tool calls from the agent's host. A device heartbeat alone cannot keep a window open.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/loss-and-safe-state-dark.svg">
  <img src="figures/loss-and-safe-state-light.svg" alt="A powered GPIO node ends a pulse or hold on its own clock: three timelines in which a silent agent, a cut data link and a gateway restart each end with the output off at the device's deadline, with nothing renewed and nothing recreated.">
</picture>

Positions show order, not measured time; spans are owner and device limits. A provider-only loss and a qualified instrument run are separate cases. Simulated only.

When the link goes down or the gateway restarts, the node can finish a hold at its lease deadline. After reconnecting, look up the same command ID for its outcome. [Recover from a lost link](guides/recover-from-a-lost-link.md#a-request-lost-its-reply)

- A pulse ends by itself. A hold ends on the node's own clock when its lease runs out, and the output returns to its safe state: `tests/test_node.py::test_a_full_table_of_running_commands`.
- Each output declares where it goes on loss, and how fast, such as the scripted loss bound for the simulated lamp.
- A node that cannot rebuild a budget after a boot treats it as spent for one period: `tests/test_node.py::test_inhibited_until_one_period_after_boot`.
- On a `host_asserted` route, the authority service admits a direct pulse only inside a window the owner armed: `tests/gateway/test_executor.py::test_a_request_after_the_window_ends_is_refused_by_the_authority`.
- The agent's last tool call must fall within the service's scripted `CALL_FRESH_MS` freshness limit. Polling for notes does not count: `tests/gateway/test_executor.py::test_the_servers_own_note_polling_keeps_no_window_open` and `tests/gateway/test_authority.py::test_wall_time_alone_cannot_keep_an_old_call_fresh`.
- A silence longer than the window's idle time closes that day's window: `tests/gateway/test_executor.py::test_a_silent_host_shuts_the_window_for_the_day`.
- A held or non-benign output also needs a local presence gesture, no older than its loss time: `tests/gateway/test_holds.py::test_hold_needs_a_local_gesture_and_lost_renew_reply_is_settled_from_health`.
- The authority starts the routine's maximum run timer before the first step, times each wait, and admits each write separately. A measured check uses a fresh reading from an authority-owned session. The simulated tests use an independently read test input. The shared serial link has no equivalent evidence for routine checks.
- An agent-requested routine needs an authority service under its own account. In the shared-account simulator, the authority refuses the run even with an exact digest approved.
- After a wait or a prior admission, a directly requested routine needs new authenticated activity from the initiating principal. The simulated host-asserted route detects silence. It cannot distinguish a provider outage behind a host that keeps calling. An `observed` route needs either independent model evidence or a verified person present. This build implements the latter.
- If authority is lost, the gateway cancels the remaining steps. `stop` sends a stop to the active output. `finish_step` lets the device end the step at its existing deadline. `tests/gateway/test_routines.py::test_authority_loss_cancels_future_steps_and_applies_declared_policy`.
- When a stop follows a confirmed device reboot, the simulated node latches immediately. An unsettled child from the previous boot and its parent both record `unknown` without a basis. The output stays fenced. `tests/gateway/test_routines.py::test_a_device_reboot_makes_the_child_and_parent_unknown_and_fences_the_output`.

### Scheduled status

The owner can set `status_every_s` for a live grant with `observe` and `watch`. The gateway records one scheduled summary per interval on the grant's registered primary route, even when no rule fires. It spends no wake allowance and provides no evidence of agent activity. It can report the state of permitted measured inputs without their values.

Only the intended principal can retrieve that status. Automated delivery requires purchase isolation for both the route and the principal. A webhook must also match the registered destination. [Reading a status](concepts/attention-and-wakes.md#read-a-scheduled-status) · [Simulated status tests](../tests/gateway/test_periodic_status.py) · [Delivery checks](../tests/mcp/test_channel_sp30.py)

<a name="supervised-starts-after-a-restart"></a>

### H1-X2

Starting an output after a gateway restart requires fresh local supervision. If a gateway restarts during a serial hold, the node keeps its existing lease deadline. The gateway blocks starts and renewals for that output, including aliases that share its budget. Stops and command lookup remain available.

The gateway reads back the original command. An unknown outcome keeps the fence in place. Recovery also needs current device health from the authenticated session. The firmware and boot must match, with no active lease or stop latch for this output. The authority waits out signed admissions and their settling times.

Only then can the owner confirm supervision at the local console. The authority binds that gesture to this gateway generation, principal and target. An early gesture, an old console prompt or continuing calls from the host cannot qualify. Another restart invalidates the gesture. The authority checks freshness again before signing. A new start still needs its own command ID and all the usual checks.

This software policy leaves the device stop and its local reset intact. Sites that require a physical reset after every restart need an independent interlock. The checks used simulated equipment and a software authenticator. [Recovery steps](guides/recover-from-a-lost-link.md#the-gateway-restarted-during-a-hold) · [Loss tests](../tests/gateway/test_loss_matrix.py) · [Restart tests](../tests/gateway/test_restart_supervision.py)

## Cameras and models

The camera and model safeguards below ran with scripted inputs.

| Rule | Enforcement check |
|---|---|
| Set the purpose, crop, mask and retention before reading any frame. The edge worker requires a valid policy and scripted zero frame retention. | `tests/workers_edge/test_worker.py::test_privacy_is_required_before_loading_any_frames` and `tests/workers_edge/test_worker.py::test_invalid_privacy_is_rejected` |
| Keep frames on the board. Crop and mask before inference. The separate tray camera can serve a masked crop by an authorized, expiring evidence handle. | `tests/workers_edge/test_worker.py::test_model_receives_only_cropped_and_masked_pixels`, `tests/workers_edge/test_worker.py::test_full_frame_crop_never_reaches_infer` and `tests/adapters/test_camera.py::test_mask_coverage_capture_and_expiry` |
| Identify no person. The object detector restricts its vocabulary to task-specific labels and rejects people in the allowlist. | `tests/workers_edge/test_worker.py::test_people_cannot_be_added_to_the_allowlist` |
| Serve model claims as `inferred` only, with the model digest and provenance grade. A stale or covered input yields `unknown`. | `tests/workers_edge/test_worker.py::test_only_allowlisted_counts_and_provenance_leave_the_worker`, `tests/workers_edge/test_worker.py::test_stale_or_future_frame_never_reaches_infer` and `tests/workers_edge/test_worker.py::test_covered_crop_is_unknown` |
| The draft bars an actor grant from binding to an unprovenanced model. In this build, the edge worker reports the grade and inferred claims. It advertises no action and refuses writes. | `tests/workers_edge/test_worker.py::test_only_allowlisted_counts_and_provenance_leave_the_worker` and `tests/workers_edge/test_worker.py::test_write_is_refused_and_no_action_is_advertised` check the worker boundary. |

[Configure a read-only edge model](guides/add-an-edge-model.md)

<a name="not-built"></a>

## What is not built or not proven

The deployment and physical checks below remain open.

- The shared-account simulator refuses direct agent writes and agent-requested routines. The [isolated simulator exercise](guides/set-up-the-authority.md) uses the external authority account for console-approved pulses and records the observed placement.
- The isolated UID and sudo checks exercised simulated equipment in a Linux guest. The deployment account and device permissions still need site verification.
- Pairing at the console is not built. The console's owner operations set and revoke grants, release a fence and settle a command; none pairs a device. Pairing runs today from local owner commands: `uv run python -m neuromast.owner` pairs the simulated plant (`serve --sim` runs it once on a new home), `uv run python -m neuromast.bookcase.owner pair` pairs one approved Pico bundle for the plant bookcase, and `uv run python examples/bench-sessions/bench_route.py pair` pairs one reviewed bench bundle over serial.
- A stopped gateway cannot report its own outage. A missing status alone cannot distinguish a gateway failure from a route or reader failure. Use an independent monitor to detect an overdue `status_every_s` report.
- No stop has cut real current. Physical cutoff, loss and limit tests await a session the owner authorizes at the bench. [Run a board session](guides/run-a-board-session.md)

### Hardware action limits

The device applies its hold-duration limit to each lease. Separate holds may run close together. A replay for initial approval does not establish that a later retune was rehearsed. Only benign, self-ending outputs may receive tunable ranges. The instrument adapter currently has no local reset for its stop latch. Pairing, writes and stops remain simulator-tested. Use the read-only path for initial integrations.

If a device stops reporting, use the [lost link guide](guides/recover-from-a-lost-link.md).

[All pages](llms.txt)
