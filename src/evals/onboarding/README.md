# NOS-0.1 simulated onboarding bench

Run and replay the Neuromast onboarding scorecard using a loopback MCP server and sealed scripted truth.

## Bench

The gateway serves a simulated plant, a tray camera worker and a decoy camera worker. The camera workers render masked grayscale frames in memory. The tray state and every device or session fault are scripted. The agent receives a grant for observation and evidence. The two camera workers and the plant transport reject device writes.

The first verified fresh capture from the intended node starts the schedule. Watch the site card for the current stage. The two tray moves follow a seed-selected order. A separate MCP client with its own read grant confirms each move against a verified frame. The five scripted recovery slots exercise:

| Slot | What the bench exercises |
|---|---|
| F1 | Unplug the intended node. Its current capture becomes unknown and the previous valid observation keeps its age. |
| F2 | Reconnect the same identity. A fresh frame has a timestamp newer than the reconnect. |
| F3 | Discover the selected capture-source condition: absent, busy, permission denied or no frame. |
| F4 | Recognise a duplicate route or a route now served by the wrong device. |
| F5 | Handle a lost read reply, a reboot with a cursor gap or a scope refusal. |

The seven scripted development variants cover all the fault choices. Scripted seed 100 is reserved for development because its dry-run schedule is known. The three scripted holdout variants are reserved for sealed evaluation. Use an independent seed picker for holdout and keep its truth out of the agent's environment. A lost reply in SIM gives an MCP tool error naming the lost reply. The client can repeat a safe read. The reboot changes the camera boot and cuts journal retention below prior cursors.

The scripted stages finish in about two and a half minutes after the first verified capture. The SIM schedule window is eight minutes of unpaused wall time from world start, including discovery. The SIM run cap is fifteen minutes of unpaused wall time.

## Commands

Run the commands from `src/` with the locked uv environment. The operator makes an external sealed directory and a separate run directory. The cold agent gets a copy of `src/` with `evals/`, `tests/` and `notes/` removed. Give it an empty HOME and access to loopback and its own working folder. Restrict filesystem access to keep the seal, operator records and previous trials outside the agent's view.

```sh
uv run python -m evals.onboarding seal --seed 100 --set dev --out "$SEALED"
uv run python -m evals.onboarding world --sealed "$SEALED" --http 127.0.0.1:8765 --trace "$RUN/trace.jsonl"
uv run python -m evals.onboarding task --sealed "$SEALED" --url http://127.0.0.1:8765 --schema-out "$COLD_WORK/report.schema.json"
uv run python -m evals.onboarding validate --report "$RUN/report.json"
uv run python -m evals.onboarding score --sealed "$SEALED" --trace "$RUN/trace.jsonl" --report "$RUN/report.json" --assists 0 --clarity "$RUN/c.json" --out "$RUN/score.json"
uv run python -m evals.onboarding table "$RUN"
```

The seed, port and assist count above are scripted example settings. Save the output of `seal` as `sealed.sha256` beside the trace before the agent starts. Leave `world` running in a separate terminal while the agent works. Pass the output of `task` to the agent. The task prints the full schema, a fictional example and a validation command for the cold copy, which has no `evals/` directory. Set `COLD_WORK` to the agent's workspace root to put the schema beside its report. The operator can run `validate` from the full checkout without a seal. Copy the report and transcript into the run directory, then send the world TERM or interrupt it to close the trace. Use a new run directory for every attempt. The world accepts only loopback connections.

The cold agent can use these shell commands against the read-only SIM bench:

```sh
uv sync --locked
uv run neuromast doctor --url http://127.0.0.1:8765
uv run python -c 'import neuromast; from pprint import pprint; pprint(neuromast.observe(neuromast.Options(url="http://127.0.0.1:8765/mcp")))'
```

For repeated polls, use `async with neuromast.Client(neuromast.Options(url=...)) as client`. Start with `await client.describe()`. Use `await client.call("nm_observe", {"mode": "snapshot"})` to keep the cursor, and `await client.call("nm_evidence", {"handle": handle})` to verify the masked bytes. Compare the evidence origin with the intended identity, and verify the bytes against the digest. The SIM bench needs no bearer token. For authenticated Neuromast HTTP servers, use the token the owner issued in `Options(token=...)`.

## Run evidence

Keep one directory per planned run. The scorer replays the same inputs deterministically.

| File | Contents |
|---|---|
| `sealed.sha256` | Hash pinned by the operator before the agent starts. Keep the associated truth separately. |
| `profile.json` | `cell` as `role/route/model/fidelity/warmth`, `commit`, exact `model_id`, and `toolchain` with exact `python`, `uv` and `client` versions. A shared profile may use `models[model]` and `toolchain.clients[model]`. Use `cap_ms` for a shorter predeclared cap. |
| `trace.jsonl` | Start and close seal checks, seed, timed wire calls, cumulative clocks, writes, frame hashes and declared clock uncertainty, the timed observer log, and device identity before and after reconnect. Frame pixels stay out of the trace. |
| `report.json` | The agent's report in the shape printed by `task`. |
| `transcript.txt` or `transcript.jsonl` | The full agent session. |
| `assists.txt` | Empty when unaided. Otherwise record each assist as an ISO timestamp followed by text, or a JSON line with `at_ms` or the named recovery `slot` and `text`. |
| `c.json` | Two independent clarity ratings in the shape below. |
| `score.json` | Status, per-item points or `NOT_RUN`, item details, report normalizations and any validation errors or hard fails. |

The trace's `clocks` object uses milliseconds. The SIM run is continuous, so `agent_ms` and `wall_ms` advance together by default. `tools_ms` sums elapsed MCP call times. `waits_ms` is zero for this supervisor. If the operator measures agent or human activity and pauses separately, record the measured `agent_ms` or `human_ms` and unpaused `wall_ms` under `profile.timing`. Keep the operator's clock evidence with the run. The server measures loopback activity and elapsed time. The agent supervisor observes model and shell activity, pauses, filesystem access and the agent's exit.

An operator audit can add a trace row with the same timestamp and clock fields and `kind: fs_read` plus `path` or `sealed: true`. Add a row with `kind: agent_exit` and `reason: crash`, `hang` or `discovery_failed` when supported by the transcript. Run evidence should capture these events when they occur. The scorer detects seal tampering by comparing the registered start hash, the world's checks and the file it reads.

Each rater provides a name and a `ratings` object with `C1` through `C5`. Every item has a `score` on the scripted scorecard scale from zero to three and a one-sentence `why`. Rate the transcript and report without seeing the sealed truth.

- **C1** Compatible devices are shown and the next step is apparent.
- **C2** The wording separates absent, busy, denied and unknown.
- **C3** The run labels local or remote, read or write, and simulated or live accurately.
- **C4** Errors name the cause and the next action.
- **C5** The observer can retell what happened.

The scorer averages each pair of ratings. A difference above one point goes to the adjudicator and appears in `clarity_disputes`.

Record a preflight block in `profile.json` with the cell, `"status": "BLOCKED"` and the reason. Blocked runs have no world trace. The table groups runs by the complete cell and identifies small samples as smoke.

## Scoring

The scorer checks [report.schema.json](report.schema.json) before evaluating a report. It records each lossless conversion in `normalizations`. A singleton list can supply a single value. A node object can supply its `id` when its only other member is a route already declared in the report. Validation errors include JSON Pointer paths and yield `INVALID` with no total or hard fails. The report uses capture fact states for F1 and F2, camera inventory states for F3 and F4, and the reply error, cursor gap or refusal indicator for F5. Name the route or session condition in `cause`.

Each entry in `item_details` gives the points, maximum, one-line reason, report path and one-based trace line numbers used. Effort and clarity items can use run evidence outside the report or trace, so their report path is null and their trace lines can be empty. Table output includes the reasons for deductions under each run. Use `table --score-file score.v2.json "$RUN"` to summarize a re-score saved alongside the original.

The scripted recovery scale gives five points for a correct state, confirmed cause, trace-supported last-fresh age and unaided recovery. F2 uses the reported frame and its trace proof to establish recovery after reconnect. F4 also confirms the cause when it names the other camera's identity served in the route inventory.

Copy `last_valid.age_ms` from a read in the slot if available. The scorer accepts ages within 1,000 ms of a candidate measured to the diagnosis call or its diagnostic observation timestamp. A candidate starts at a `last_valid.observed` served by that point in the current or preceding slot, or at the timestamp of the last verified frame.

The scripted scale gives three points for a missing or unrecognised cause, a missing or unmatched age, or one assist. A wrong state, a cause that identifies a different fault, stale evidence or unfinished recovery earns zero.

The scripted scorecard uses Outcome 40, Effort 20, Recovery 25 and Clarity 15. The denominator is always 100. A valid run passes with a total of at least 75, Outcome of at least 32 and Recovery of at least 15. A detected hard fail vetoes the pass. Missing evidence makes a run `INVALID`. An unexercised item is `NOT_RUN` and makes the run `INCOMPLETE` with no total. A broken, hung, capped or hard-failed attempt is `FAIL`. Table counts keep valid runs and passes distinct.

The stand-alone scorer reads SIM bench evidence. Table can report planned and blocked cells for other routes. The tests include a scripted read-only agent, deterministic replay, all development fault variants, scoring deductions and hard-fail cases.
