# Attention and wakes

See how a watched reading becomes a note and how the gateway limits wakes.

An objective says what the owner wants watched. A notification rule, also called a trigger, names the inputs, condition and route. The gateway evaluates it even when the agent is idle.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wake-path-dark.svg">
  <img src="../figures/wake-path-light.svg" alt="A wake needs an eligible route with budget; a storm leaves one summary: a decision flow from a fired rule, where an ineligible or non-urgent event stays in the ledger, a spent budget collapses firings into one stored summary with counts, and only an eligible route with budget reserves and sends a wake note.">
</picture>

The simulated watch. A wake note grants no authority, and a host turn needs its own evidence.

## From rule to note

An agent can replay and arm a measured-input notification rule within its grant. A wake also needs an owner-registered route. Computed or inferred inputs and requests to send a crop require local digest approval. The default simulator setup supports summaries. The tutorial uses a simulated route fixture to exercise wakes.

The gateway reserves a wake from the route's budget before dispatch. The grant sets limits for rolling hour and day windows. Once the allowance is spent, further firings collapse into a summary.

## Read a scheduled status

The owner sets `attention.status_every_s` in a grant that includes `observe` and `watch`. The grant's primary route must be registered and listed in `attention.routes`. Omit the interval to disable these reports. The default simulator has no registered route.

The first eligible gateway tick starts the interval. A restart keeps the deadline. After downtime, the gateway produces at most one overdue report and starts the next interval at the actual report time. A change of interval or primary route starts a new interval. A status spends no ordinary or reserved wake allowance.

Use `nm_observe` in `changes` mode with your last cursor, or poll for `summary` notes without an objective filter. Look for an ID beginning with `occ:status-` and `origin` set to `schedule`. Check `at` to see when the gateway was running. The `state` of each included measured input tells you whether its reading was fresh, stale, blind or unknown. The gateway leaves `value` null to keep readings private. If the evidence policy or byte limit excludes those details, the report contains only its timestamp and identifiers.

The report belongs to one principal, even on a shared route. A route set to `read` or a lack of purchase isolation leaves the report available for manual retrieval. A webhook needs an active subscription to the exact registered destination. A stopped gateway cannot diagnose a missed report. Check the gateway and delivery path independently if a status is overdue.

## What the ledger can prove

A rule occurrence, delivery, retrieval, host run and effect each have their own record. A retrieved note shows a client fetched it. A host run needs its own evidence. A note grants no authority.

A notification rule asks for attention. A routine is an executable sequence that can request outputs. The owner approves the routine digest locally, and the authority admits each write.

Trace a wake from rule replay through retrieval. [Watch and wake tutorial](../tutorials/watch-and-wake.md)

## Where this is enforced

- The tests exercise replay conditions, route eligibility, budget persistence and note recovery. [Attention tests](../../tests/gateway/test_attention.py)
- The status tests use simulated measurements and a local recording of delivery attempts. [Status tests](../../tests/gateway/test_periodic_status.py) · [Route tests](../../tests/mcp/test_channel_sp30.py)
- The gateway tracks wake reservations and writes summaries. [Attention code](../../neuromast/gateway/attention.py)

[Docs home](../index.md) · [All pages](../llms.txt)
