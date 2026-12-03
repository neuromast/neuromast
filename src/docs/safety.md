# Safety

See what stops an output, what enforces each limit and who approves, in this build.

**Status.** The safety paths below ran against simulated equipment. The physical stop, cutoff and hardware limits await owner commissioning. [Build status](status.md)

## Four safety requirements

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/safety-four-dark.svg">
  <img src="figures/safety-four-light.svg" alt="The LED stop lives in the circuit, the limits in the Pico, approval at the console: on the Pico LED sample, stop contact A opens the LED current without firmware, the Pico ends each pulse on its own clock and enforces the owner's caps, and the owner approves a routine's digest at the console; the agent holds no key." width="720">
</picture>

*The four safety items on one acting sample, each under the part that enforces it. The limits are scripted values in the sample, so none is shown. Simulated only.*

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
- H1-X2 remains a strict expected failure in simulation. The device reaches its safe state, but the policy for a new supervised start after gateway restart is open. [The open restart policy](#h1-x2)
- Pairing at the console is not built. The console's owner operations set and revoke grants, release a fence and settle a command; none pairs a device. Pairing runs today from local owner commands: `uv run python -m neuromast.owner` pairs the simulated plant (`serve --sim` runs it once on a new home), `uv run python -m neuromast.bookcase.owner pair` pairs one approved Pico bundle for the plant bookcase, and `uv run python examples/bench-sessions/bench_route.py pair` pairs one reviewed bench bundle over serial.
- The scheduled status is not built. The grant's attention block carries `status_every_s`, but the gateway does not read it, so no scheduled status note is sent to tell quiet from broken.
- No stop has cut real current. Physical cutoff, loss and limit tests await a session the owner authorizes at the bench. [Run a board session](guides/run-a-board-session.md)

<a name="h1-x2"></a>

### Supervised starts after a restart

In simulation, a held output returns to its safe state when the gateway restarts. A new command may then start when the authority receives fresh evidence of supervision. Installations that require a local reset after every restart need an independent interlock. [Restart test](../tests/gateway/test_loss_matrix.py)

### Hardware action limits

The device applies its hold-duration limit to each lease. Separate holds may run close together. A grant restored after revocation can also make earlier approvals effective again. An acting rule can arm through the console without a replay. Approvals also bind to the rule digest and may survive a calibration change. The instrument adapter currently has no local reset for its stop latch. Pairing, writes and stops remain simulator-tested. Use the read-only path for initial integrations.

If a device stops reporting, use the [lost link guide](guides/recover-from-a-lost-link.md).

[All pages](llms.txt)
