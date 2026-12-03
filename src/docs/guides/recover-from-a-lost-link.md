# Recover from a lost link

Restore a reading or look up an uncertain command without repeating its effect.

**Status.** The steps below use the simulator's recovery tests. During an authorized physical session, use the device's local stop if safety depends on an output being off.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/loss-and-safe-state-dark.svg">
  <img src="../figures/loss-and-safe-state-light.svg" alt="A powered GPIO node ends a pulse or hold on its own clock: three timelines in which a silent agent, a cut data link and a gateway restart each end with the output off at the device's deadline, with nothing renewed and nothing recreated.">
</picture>

Positions show order, not measured time; spans are owner and device limits. A provider-only loss and a qualified instrument run are separate cases. Simulated only.

## A sensor reading went unknown

Read `nm_observe` with `mode: snapshot`. Check the fact's `state`, `why` and `observed`. An `unknown` fact has a null value. Use `last_valid` only as history.

| What you see | What to check |
|---|---|
| `open_circuit` | Check the probe path. A dry pot still returns a current count. |
| `no_response` | Read `nm_describe` with `what: thing` and the thing ID. Check health, `boot` and `rev`. |
| Stale or blind input | Inspect the producer and observe again after it reports a current sample. A calibration change can invalidate derived facts. |

The gateway reconnects when the device returns. Read a fresh snapshot after recovery. If you are polling and your saved cursor returns a gap, use the new snapshot and its cursor. [Probe states](../troubleshooting.md#a-dry-pot-or-an-unplugged-probe)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/request-recovery-dark.svg">
  <img src="../figures/request-recovery-light.svg" alt="A missing write reply means: look the command up before any new write. The gateway reads the device back by cmd; a recorded outcome settles the receipt, and an unknown command stays fenced and is never resent.">
</picture>

What the gateway does when a write's reply is lost or it restarts mid-write (device contract DC-26). Stop still works while the output is fenced. Simulated only.

## A request lost its reply

1. Keep the original `cmd` from the request. Call `nm_observe` with `mode: command` and that `cmd`.
2. Read `state`, `receipt` and any `basis`. `unknown` leaves the outcome unsettled. The device may have accepted the write before the reply was lost.
3. Check the same record again after recovery. Keep the output fenced while an earlier command is unsettled. Reconnection or a new boot alone cannot establish what happened.

Never infer success, failure or safety from silence. Never send a replacement command to resolve uncertainty. If you need to stop, use the local stop. A permitted MCP stop can also pass the command fence when the device is reachable. [Safety controls](../safety.md#local-stop)

From `src/`, run `uv run python examples/stories/lost-reply/client.py`. The simulated story shows `unknown` followed by `completed` with basis `reported` under the same receipt. A report is the device's account of the result. [Story output](../../examples/stories/lost-reply/README.md) · [Command lookup fields](../reference/tools/nm_observe.md)

[Docs home](../index.md) · [All pages](../llms.txt)
