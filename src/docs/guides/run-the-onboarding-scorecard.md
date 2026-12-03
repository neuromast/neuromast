# Run the onboarding scorecard

Run the simulated NOS-0.1 onboarding bench and keep enough evidence to score and replay a trial.

**Status.** Use the locked environment and a read-only loopback bench. The world simulates the plant, camera and faults. The scorecard measures outcome, effort, recovery and clarity. It checks whether a new agent finds the intended camera, verifies fresh evidence and recovers from scripted failures.

## Rehearse scoring

From `src/`, run `uv sync --locked` and `uv run python -m docs._snippets.scorecard_smoke`. The [smoke script](../_snippets/scorecard_smoke.py) uses a scripted agent, a simulated clock and synthetic clarity ratings. It exercises the real loopback transport and scores the resulting trace.

Expected scripted output:

<!-- include: docs/_snippets/scorecard_smoke.txt -->
```text
valid: 100/100
| Role | Route | Model | Fidelity | Warmth | Planned | Blocked | Attempted | Valid | Pass | Per-run scores |
|---|---|---|---|---|---:|---:|---:|---:|---:|---|
| A | sim-bench | scripted-agent | SIM | COLD | 1 | 0 | 1 | 1 | 1 of 1 (100%) | run: 100/100 (40/20/25/15, valid) |

- A / sim-bench / scripted-agent / SIM / COLD: smoke, not reliability.
```

## Run an operator trial

From `src/`, set `SEALED` to a new operator-only directory outside the agent's view. Set `RUN` to a separate new run directory. Give a cold agent an empty home and a source copy without `evals/`, `tests/` or `notes/`. Enforce the access limits from the [bench instructions](../../evals/onboarding/README.md).

Run each line at its stage. The seed, port and assist count below are scripted examples:

<!-- include: docs/_snippets/scorecard_commands.sh -->
```sh
uv run python -m evals.onboarding seal --seed 100 --set dev --out "$SEALED"
uv run python -m evals.onboarding world --sealed "$SEALED" --http 127.0.0.1:8765 --trace "$RUN/trace.jsonl"
uv run python -m evals.onboarding task --sealed "$SEALED" --url http://127.0.0.1:8765 --schema-out "$COLD_WORK/report.schema.json"
uv run python -m evals.onboarding validate --report "$RUN/report.json"
uv run python -m evals.onboarding score --sealed "$SEALED" --trace "$RUN/trace.jsonl" --report "$RUN/report.json" --assists 0 --clarity "$RUN/c.json" --out "$RUN/score.json"
```

1. Save the hash from `seal` as `sealed.sha256` in the run directory before the agent starts.
2. Leave `world` running in another terminal. Give the agent the output of `task`. `--schema-out` writes the report schema into the agent's cold folder (`$COLD_WORK`), so the agent can check its own report.
3. Save the agent's report and transcript. Stop the world to close the trace. Run `validate` on the report: a report that does not match the schema scores `INVALID`, never a hard fail. Have independent raters fill out `c.json`, then run `score` with the actual assist count.
4. Run `uv run python -m evals.onboarding table "$RUN"` to summarize the scored cell.

Keep the pinned seal hash, run profile, timed trace, report, full transcript, assist log, clarity ratings and score. The trace keeps frame hashes and identity. Frame pixels stay out of it. See the [evidence format](../../evals/onboarding/README.md#run-evidence).

If the run reports `INVALID`, check missing evidence and the seal. An `INCOMPLETE` run has an unexercised item. Keep blocked, invalid and failed attempts visible in the table. Three passes in a cell are a scripted smoke sample. Use the cell counts to describe those attempts without inferring a reliability rate. [Scoring rules](../../evals/onboarding/README.md#scoring)

[All pages](../llms.txt)
