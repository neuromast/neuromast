# Fleet setup and recovery

Use registered channels to propose a bounded program, rehearse a missing input and check a deployment by its original receipt.

## Start from connected tools

Call `tools/list`, `nm_fleet_inventory({})` and `nm_fleet_status({})`. Match the site, registered names, units, local model pins, minimum interval, current revision and `access`. Check `busy`, `unconfirmed` and `clock_ready` before changes. A Pi that booted with the clock behind its last sample needs time synchronization.

| Access | Available work |
| --- | --- |
| `read` | Read inventory, status, review and history. Offer a candidate program in chat if requested. |
| `propose` | Also stage a plan, replay it and check dependencies. Hand the exact revision to the owner. |
| `operate` | Also deploy, run, roll back and stop within the site's permissions. Approval stays local. |

If an expected tool is missing, report what the session actually exposes. Never use a local owner command to get around the session. A gateway and a fleet can share one stdio connection. Check each grant independently.

## Owner setup on a new host

Skip this section for an existing MCP session. The owner runs these commands from the checkout's `src/`. Use `.venv/bin/neuromast` as the executable. Keep the same private `--home` immediately after `fleet` for all commands on one site.

1. Use `fleet discover` for Linux host information and USB candidate names. It opens no serial port. On a Zero 2 W start with `fleet --home SITE commission --host pi_zero_2w`. Read the actual memory and uptime under `observed.host`. If CPU temperature is unavailable, omit that step. CPU temperature measures the chip.
2. Review `supplied`, `blocked`, `untested`, the program and the scripted replay. Add `--save` to the same command to stage a new private home. This does not deploy. If a home exists, inspect it or choose a new one. Do not overwrite it.
3. Start the server using `fleet --home SITE serve` for reads, `serve --propose` for planning, or `serve --operate` for trusted operators. Give the agent the MCP connection only. For a real paired gateway, the owner may instead attach `--fleet-home SITE --fleet-access propose` to their stdio gateway. Attached real fleets require observe access and their writes also require build scope.

For dedicated sensor boards, check the carrier pins, logic levels and USB data path first. A bare Zero 2 W has no analog input. A Pico on its USB OTG data port can read an analog probe. Linux GPIO inputs use chip and line metadata verified by `fleet gpio-info --chip DEVICE`. Header positions and GPIO offsets differ.

The owner can add `--board NAME FAMILY PORT UID` to the commission command for a previously identified board without opening it. `--identify-dedicated NAME FAMILY PORT` interrupts a dedicated MicroPython board **even in preview**. Opening a REPL can reset the board before identification. The owner verifies the port, UID, chip and firmware. Use `pico`, `esp32` for classic, `esp32-c3` or `esp32-s3`. A missing ESP32 variant selects classic. GPIO9 is outside the C3 sensor pin list. Never force a different family past a failed identity check. See `docs/guides/add-a-sensor-board.md` for the pin matrix.

Add only connected sensors. For SHTC3 supply SDA then SCL. For an ADC dry index use measured wet, dry and disconnected values. Overlapping open and wet readings cannot establish a reliable disconnect threshold. RAM sampling can interrupt the board on every cycle. A resident installation writes a boot file and resets the board. Verify a backup and recovery path with the owner beforehand.

## Propose a first Pi program

For a commissioned Zero 2 W named `host` with the two listed channels, send the following arguments to `nm_fleet_plan`. Use the site's real names if different. The 64 MiB threshold is illustrative. Proposal access is sufficient.

<!-- include: skills/setting-up-a-neuromast-device/assets/zero-plan.json -->
```json
{
  "program": {
    "version": 1,
    "name": "zero_memory",
    "interval_s": 60,
    "steps": {
      "memory": {"op": "read", "device": "host", "channel": "memory_available_mib"},
      "uptime": {"op": "read", "device": "host", "channel": "uptime_s"},
      "low_memory": {"op": "threshold", "source": "memory", "test": "below", "value": 64}
    }
  }
}
```

Use the full `sha256:` revision returned by the plan in place of `REV`. For each replay supply every read step, keyed by step name. Replay is scripted. A missing input is null.

Report `readiness.blocked_steps`, `fixture_dependent_steps` and the device-specific `owner_checks` from preflight. A missing model can pass that check if a later approved download is allowed. Check the reported model state. Leave physical verification open until the owner has witnessed it.

1. `nm_fleet_preflight({"revision":"REV"})` checks host and dependencies. It can query loopback model tags. It never opens a board or downloads weights.
2. `nm_fleet_replay({"revision":"REV","readings":{"memory":120,"uptime":600}})` should give `low_memory` false.
3. `nm_fleet_replay({"revision":"REV","readings":{"memory":null,"uptime":600}})` should give unknown memory and threshold while uptime remains fresh.
4. `nm_fleet_review({"revision":"REV"})` supplies the change from the active graph, state ID, operations and approval status.

Show the exact revision, changed steps, interval, device operations and remaining checks. For `resolve_checks`, name the failed dependency and the next check. For `owner_review`, the owner checks the exact sources and approves locally. End a proposal-only task here, including when an isolated fixture plan already says `deploy`.

## Combine a Pi and Jetson

Use separate sites and revisions. Share the Pi's selected snapshot through an owner-configured, read-only SSH route bound to the active Pi revision. Preserve the original timestamp. On the Jetson, pair the registered peer channel with its own sensors. Rehearse loss by setting the peer read to null. Independent local readings can stay fresh. An inference depending on the missing input stays unknown. Try `.venv/bin/python examples/fleet/rehearse_pi.py` for the two-site rehearsal.

For an existing loopback Ollama service, the owner checks `fleet models` and chooses `--model TAG SHA256` during commissioning. The default is cached weights only. A pull requires the owner's explicit `--allow-pull` choice and an approved deployment. With `--require-gpu`, a missing GPU allocation blocks the model result. For a managed service, the owner also pins the executable, local cache and a dedicated non-default port with `--managed-ollama EXECUTABLE SHA256 MODELS_DIR --ollama-port PORT`.

Never direct an agent-supplied executable or URL at the host. Use `classify` for a local linear classifier or `generate` with named inputs, bounded choices and expected-answer checks. Replay skips generative inference and external workers. Report a real model result only after successful deployment checks and a fresh output. An allocation report alone cannot establish Jetson performance.

## Operate a reviewed revision

Check that the user requested the change, the session permits operation, preflight succeeded and a fresh review says `deploy`. Compare `changes.base` and the requested revision to what the owner reviewed. Save the pair of `revision` and pre-call `state_id` plus the action. Send that state ID as `if_state` for `nm_fleet_deploy`, `nm_fleet_run` or `nm_fleet_rollback`. Use only the active revision for a run and the previous revision from status for rollback. On `state_changed`, read status and review the exact new diff before considering another change.

Deployment tries one cycle. Check `outcome`, model checks, current `active`, `health`, `issues`, timestamps and `last.facts`. Report each fact's state, age, origin and kind. `last_valid` is history. Wait for the reported cooldown before another sample. A running site does not imply ongoing sampling. Check `watching` and `next_sample_at`. The owner can run `fleet --home SITE watch` independently or use `serve --operate --supervise` for the connection's lifetime. `nm_fleet_stop` disables future cycles. It cannot stop a physical load.

## Recover a fleet operation

If a deploy, run or rollback gave no reply, do not repeat it. In place of `BEFORE` use the exact `if_state` sent with that request. Read only these two tools first.

1. `nm_fleet_history({"receipt":"BEFORE"})`
2. `nm_fleet_status({})`

Match the receipt's operation, action and revision to the original request. A completed receipt describes the historical outcome. Only current status supplies live facts. Another client could have used the same starting state, so a mismatched receipt proves nothing about your change.

- A `started` event alone, `no_receipt`, `no_confirmed_result`, or an unknown outcome cannot prove success or failure. If no state was saved, inspect status and recent history and report what remains unknown.
- While `busy` is true or `in_progress` is present, wait and read again. If `unconfirmed` remains after the worker exits, leave sampling paused and direct the owner to inspect the devices locally. The owner alone can acknowledge the matching operation. Its original result remains unknown.
- For history pagination use `after` with the saved cursor. On a gap read full status. Never pass a cursor, a view hash or a new state ID as the missing operation's receipt.
