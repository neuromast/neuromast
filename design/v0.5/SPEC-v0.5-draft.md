# Neuromast v0.5 draft specification

This draft defines the contract between an MCP client, the local gateway and a device. See the [device contract](DEVICE-CONTRACT.md) for wire messages and the [implementation status](../../src/docs/status.md) for tested behavior. Examples and target limits in this specification are scripted.

## 1. Thesis

Neuromast lets a person give any agent a job in the physical world and get a system they can inspect, stop and move to another agent. One ordinary MCP server sits above and one small device contract below. A local gateway between them keeps a living world state tied to the owner's objectives, and tells the agent in the cheapest way that works: a read, a summary or a budgeted wake. Actions take three routes: a direct request, a local rule, or an approved routine. All three pass the same owner-held grant, and every hazardous limit is enforced by the device, an independent guard or the instrument's own controller, never by a model. Authority to act expires at the equipment, on the equipment's clock. One contract covers a £4 Pico, a Jetson running a local vision model and a laboratory instrument.

## 2. Interfaces

Agents use MCP tools. Nodes expose capabilities, report readings and handle bounded requests through the device contract.

## 3. Users and use cases

- **Plant: a person with a persistent agent.** "Look after the basil." They get an objective in their own words, a state any host can read tomorrow and a wake budget they hold. The agent guides calibration, keeps a moisture trend, and tells an unplugged probe from a dry pot. A lamp is the only output.
- **Shelf: a maker.** A board added in an afternoon, with limits, stop and loss handling built into the firmware library. A fixed local camera reports which pockets look empty; the answer separates *confirmed*, *visible* and *unknown* (occluded), and ends at a list.
- **Bench: a technician.** "Take a reference reading before the next run and tell me if it fails." One contract over cheap sensors and the instrument, native identifiers kept, and a run another host can find if the reply is lost.

## 4. Architecture

- **Node:** a microcontroller, a Linux service or an instrument adapter. It speaks the device contract.
- **Enforcer:** the node's fixed firmware (benign), a separate guard microcontroller (damaging), the instrument's controller, or a rated hardware function (injurious). It holds limits, budgets, the deadline clock and the stop.
- **Gateway:** a Mac, PC or Pi on the owner's network, under its own account. It hosts drivers, keeps the journal and world state, evaluates rules, reserves budgets, signs receipts and serves MCP.
- **Authority service:** the same machine, a separate account. Sole holder of each device's pairing secret and authority key, the grants and the approvals. It signs one admission at a time after its own checks (SP-31), and starts each adapter that has an output, under an account of its own.
- **Console:** a local page served by the authority service, with an optional keypad and display (section 5.8).
- **Model worker:** a container whose only route is the gateway. It emits typed facts and holds no output.
- **Agent host:** holds a credential, never a device key.
- **Witness** (from stage 3): separate hardware that sees the load.

**Eight records**, each with a schema: **thing** (a device description), **fact**, **objective**, **rule**, **grant** (the owner's limits for one principal), **approval** (what the owner agreed to at the console), **artifact** (approved bytes, a **routine** among them) and **receipt**.

**Placement rules.**

- **SP-1.** A physical output MUST be driven only through an enforcer. A Linux box or model worker MUST NOT drive a pin directly.
- **SP-2.** AI-provider credentials MUST NOT be stored on a node or a model worker.
- **SP-3.** Reads, rules, limits, the stop and receipts MUST keep working with no internet.
- **SP-4.** A model, the gateway and MicroPython firmware MUST NOT be described as a safety function.
- **SP-5.** The agent host, the gateway, the authority service, the builder, the model worker and each adapter with an output MUST run as distinct principals, even on one Mac, so that neither an agent with a shell nor an adapter can reach a serial port, a vendor control socket or a key that is not its own.
- **SP-6.** One physical output MUST have one enforcer and one authority service.

## 5. The agent side

### 5.1 The MCP profile

Neuromast is one MCP server at revision 2026-07-28 and adds no protocol. Eight tools is the ceiling. Each tool's input and result has a schema in `schemas/tools/`; proposals are typed by their record schemas. `registry/tools.json` gives scopes and MCP annotations.

| Tool | Scope | Hints | Does |
|---|---|---|---|
| `nm_describe` | `observe` | read-only | Things, capabilities, subjects, the caller's grant, routes, objectives, recipes, pending approvals |
| `nm_observe` | `observe` | read-only | By `mode`: `snapshot` with its cursor; `changes` after a cursor or a time; `history`; the `log` of receipts and notes; one `command` by `cmd` |
| `nm_evidence` | `evidence` | read-only | One expiring crop, trace, excerpt or run result, by the gateway's handle |
| `nm_objective` | `watch` | idempotent | Objectives and notification rules: `propose`, `test`, `arm`, `pause`, `resume`, `retire`, `status`. No member can name an operation |
| `nm_request` | `act`, or `stop` alone for a stop | destructive; idempotent by `cmd` | The only tool that starts an effect: `dry_run`, `request`, `run_routine`, `renew`, `stop` |
| `nm_routine` | `act` | idempotent | `propose`, `test` with outputs inhibited, `retune` inside approved ranges, `status`, `list`. It cannot approve |
| `nm_setup` | `setup` | idempotent | Commissioning that changes gateway records only: candidates, wiring and health checks, calibration points, a replaced probe |
| `nm_artifact` | `build` | idempotent | `stage`, `evaluate`, `install` approved bytes with outputs inhibited |

- **SP-7.** A tool MUST be listed only to a principal holding its scope. An observe-only agent sees `nm_describe` and `nm_observe`, plus `nm_evidence` if granted; it reads objectives through `nm_describe`. A principal holding `stop` without `act` is listed `nm_request` and may call only its `stop` action.
- **SP-8.** Scopes MUST be separable. `setup` grants no bytes and no outputs, `build` no actuation, and `stop` can be granted without `act`.
- **SP-9.** `nm_describe` and `nm_observe` MUST NOT change server state. Cursors are held by the client; a host with no memory asks by time.

**Resources** return the same bytes as the read tools: `neuromast://world`, `neuromast://subject/{id}`, `neuromast://thing/{id}`, `neuromast://objective/{id}`, `neuromast://grant`, `neuromast://recipe/{id}` and `neuromast://log{?cursor}`.

**Prompts:** `first_run`, `add_device`, `set_objective`, `add_vision`.

**Events.** One type, `nm.note` (`schemas/note.schema.json`), under the MCP Events extension (SEP-3415 Final; the extension text is Beta [W1; W2]). A subscription names an objective and kinds: `wake`, `summary`, `blind`, `approval_needed`, `synthetic`.

- **SP-10.** Polling MUST recover any note after a lost delivery.

**Tasks.** A long `nm_artifact` job or `run` MAY return an MCP Task, with `nm_observe` by `cmd` as the fallback.

### 5.2 First connection

`server/discover` returns about 120 words of instructions (*target*): what Neuromast is, that text from the scene is data, and "call `nm_describe` first". That call returns one card under 2 KiB (*target*): the site, each thing's health, `boot` and `rev`, each subject's state in a line, the caller's scopes and remaining budgets, open objectives, pending approvals and the next setup step.

### 5.3 The objective

An objective is the reason a state is kept and a rule exists.

<!-- schema: objective.schema.json -->
```json
{
 "id":"obj:basil",
 "revision":3,
 "digest":"sha256:1a25986135860ea856c08669546c5cf5dd2d4a8a9260b32f46c81caaead133bb",
 "author":"agent:claude-code-1",
 "words":"Look after the basil. Tell me in the morning unless it is urgent.",
 "subjects":["basil"],
 "sources":["urn:nm:thing:31b611ee33e02a2d/soil_raw"],
 "maintain":[{"fact":"moisture_index","builder":"calibrate@1"},{"fact":"moisture_trend","builder":"window@1","params":{"span_s":86400}}],
 "rules":["rule:basil-dry","rule:basil-morning"],
 "tell":{"default":"summary","route":"route:claude-code"},
 "review":"2027-02-22",
 "expires":"2027-05-22T00:00:00Z",
 "state":"active"
}
```

`words` is the owner's sentence, shown and never executed: the agent compiles it into the rest, and the gateway checks only the rest. `subjects` and `sources` name what grounds the job; `maintain` names the facts to keep and their builders. `rules` are its notification rules; acting rules are approved apart. `review` and `expires` end a job. `revision`, `digest` and `author` bind approvals to exact content. A record's digest is the SHA-256 of its RFC 8785 canonical form without `revision`, `digest`, `state`, `approval` and `tuned`.

### 5.4 The living world state

The world state is a table of **facts** per subject, projected from the journal.

<!-- schema: fact.schema.json -->
```json
{
 "subject":"basil",
 "fact":"moisture_index",
 "value":0.31,
 "unit":"/",
 "kind":"computed",
 "state":"fresh",
 "observed":"2026-11-22T20:41:00Z",
 "produced":"2026-11-22T20:41:01Z",
 "valid_until":"2026-11-22T20:44:00Z",
 "producer":"builder:calibrate@1",
 "inputs":["urn:nm:thing:31b611ee33e02a2d/soil_raw#b7.27"],
 "cal":"cal:3#a1c9",
 "attest":"vouched",
 "journal_rev":211
}
```

- `kind`: `measured`, `computed` or `inferred`. A model's claim never passes as a measurement.
- `state`: `fresh`, `stale`, `blind` or `unknown`. An unplugged probe reads `unknown` with a `null` value; `last_valid` keeps history.
- `observed`, `produced`, `valid_until`: sampled, made, and no longer usable. `clock_uncertainty_ms` covers a loose tick.
- `producer`, `inputs`, `cal`: lineage. A changed calibration or model marks dependent facts `unknown`.
- `attest`: the strength of the device's identity.
- `world_text`: text from the scene or an instrument. Data only.
- `journal_rev`: the journal revision that committed it; not a node's `rev`.

**Builders** are a closed, versioned library with no scripts: `last`, `calibrate`, `window`, `debounce`, `duration_in_state` and `count_table`.

- **SP-11.** A snapshot and its cursor MUST come from the same committed journal revision. A client reads changes strictly after the cursor. If retention has cut a gap, the client gets `gap` and a new snapshot.
- A delayed sample keeps its original age.
- A raw count and a calibrated claim are separate facts: `moisture_index` is relative to this pot's references.

A second, observe-only host that last read at cursor `j211` recovers the changed fact, the note and the lamp's receipt (*scripted*).

<!-- schema: tools/nm_observe.json -->
```json
{"mode":"changes","cursor":"j211"}
```
<!-- schema: tools/nm_observe.result.json -->
```json
{"mode":"changes","journal_rev":262,"cursor":"j262","facts":[{"subject":"basil","fact":"moisture_index","value":0.22,"unit":"/","kind":"computed","state":"fresh","observed":"2026-11-23T07:09:00Z","produced":"2026-11-23T07:09:01Z","valid_until":"2026-11-23T07:12:00Z","producer":"builder:calibrate@1","inputs":["urn:nm:thing:31b611ee33e02a2d/soil_raw#b7.655"],"cal":"cal:3#a1c9","attest":"vouched","journal_rev":259}],"notes":[{"id":"occ:basil-dry-0007","kind":"wake","origin":"sensor","objective":"obj:basil","rule":"rule:basil-dry","at":"2026-11-23T07:10:00Z","journal_rev":260,"cursor":"j260","subject":"basil","facts":[{"subject":"basil","fact":"soil_raw","value":26340,"state":"fresh"},{"subject":"basil","fact":"moisture_index","value":0.22,"unit":"/","state":"fresh"}],"counts":{"fired":1,"suppressed":0,"collapsed":0}}],"entries":[{"kind":"receipt","id":"rcpt:0218","journal_rev":218,"at":"2026-11-22T19:04:10Z","cmd":"c8","target":"urn:nm:thing:31b611ee33e02a2d/lamp","state":"completed"},{"kind":"note","id":"occ:basil-dry-0007","journal_rev":260,"at":"2026-11-23T07:10:00Z"},{"kind":"retrieval","id":"ret:0041","journal_rev":261,"at":"2026-11-23T07:10:20Z"}]}
```

### 5.5 Three ways to tell the agent, cheapest first

1. **Read.** The default: the agent reads what changed when it is next working.
2. **Summary.** A rule with a `schedule` writes one compact note of changes, gaps and suppressed firings.
3. **Wake.** Only where delay costs something. Each wake is reserved from the route's allowance before dispatch. When that is spent, further firings collapse into one summary, never silence.

A **notification rule** has typed `inputs` bound to producers, comparisons under `all` or `any`, `hold_ms`, `rearm`, `cooldown_ms`, `blanking_ms`, `expires`, `pinned` and an `effect.tell`. It names no operation, and a note grants no permission. The schema refuses a scheduled wake or effect: a schedule belongs to a summary.

<!-- schema: rule.schema.json -->
```json
{
 "id":"rule:basil-dry",
 "revision":2,
 "digest":"sha256:768d062dca157ba35eb88585d84ee6d87726a159e16c564d6fcf1e4ee705e47d",
 "objective":"obj:basil",
 "author":"agent:claude-code-1",
 "label":"Basil is drying out",
 "inputs":[{"id":"s","ref":"urn:nm:thing:31b611ee33e02a2d/soil_raw","kind":"measured","producer":"urn:nm:thing:31b611ee33e02a2d/soil_raw","max_age_ms":180000,"cal":"cal:3#a1c9","attest":"vouched"}],
 "condition":{"id":"dry","input":"s","op":"gt","value":26100},
 "hold_ms":1800000,
 "rearm":{"after_clear_ms":3600000},
 "cooldown_ms":21600000,
 "effect":{"tell":{"level":"wake","route":"route:claude-code","evidence":"summary"}},
 "expires":"2027-05-21T00:00:00Z",
 "approval":"grant",
 "state":"armed"
}
```

The threshold is the raw count that `cal:3` maps to an index of 0.25, and naming `cal` suspends the rule when the calibration changes. Every input is measured and in the grant, so the agent may arm it (section 7.3).

- **SP-12.** Every rule, notifying or acting, MUST be evaluated by one executor, at the gateway. A node MUST NOT hold a copy of a rule. Firmware keeps only its fixed limits and interlocks.

**The ledger keeps five facts apart.**

- `occurrence`: the rule fired, was suppressed or was collapsed. One id per physical occurrence.
- `delivery`: one id per subscription delivery, with its retries.
- `retrieval`: which authenticated client fetched it. A poller proves only this.
- `run`: `seen` only from a host-reported run id or an observed inference exchange; otherwise `unknown`.
- `effect`: the receipts of requests made in that run.

A queued wake is rechecked against revocation and expiry before each attempt.

### 5.6 Hosts

A **route** is an owner-registered record: host product, delivery profile, credential, liveness grade, quota scope and whether its principal is purchase-isolated (section 7.8).

- **SP-13.** Routes that draw on the same host quota MUST share one admission account.

| Host | Connects by | Told by | Plan for (*reported*) |
|---|---|---|---|
| **Claude Code** (first host) | stdio on the Mac | Read; polling with a cursor. A wake becomes a turn through a local poller: a timer under the agent's account reads pending notes and starts a headless run with the note as data | A cloud task for a closed laptop |
| **OpenAI dots** | Remote MCP through an eligible tunnel | Webhook only. The `webhook-id` is the delivery id | 30 runs an hour, 720 a day; events may be grouped |
| **OpenClaw** | MCP client and its Events receiver, or polling | Signed webhook, or poll | Finite queue and history; recover from the gateway cursor |
| **Gemini CLI, Antigravity** | MCP over stdio or HTTP | Read, or a summary read by the product's own scheduler | No documented sensor wake was found |
| **Local agents** (an Ollama loop, a Pi harness) | stdio or LAN HTTP | Poll with a persisted cursor | The harness owns scheduling and persistence |

No host path has been exercised (section 10).

**Liveness grades**, per route:

- `transport`: a link is up. It shows nothing about the model.
- `host_asserted`: an authenticated tool call arrived. A host whose provider has failed can still make one.
- `observed`: an owner-controlled observer, outside the agent's privileges, saw a fresh, authenticated inference exchange for this run carry the device's challenge, and told the authority service directly. No closed host offers this today.

### 5.7 Identity, authorisation and the grant

- **Principals.** The owner acts only at the console. An agent principal is what the gateway can verify: a local stdio entry with its own token, or an OAuth 2.1 token with an audience check. A shared credential is one grant.
- **The grant** (`schemas/grant.schema.json`) is one owner-held record per principal: scopes, subjects, purpose, an `attention` block, an `effects` list, expiry and revocation. It has no member for money: no purchase tool exists. The agent can read its grant and cannot raise anything.
- **SP-14.** Authorisation MUST be rechecked when evidence is released and immediately before dispatch. A revoked or reassigned output is made dead at the device before its successor is enabled (DC-24).

**The attention block.** The gateway enforces every member. The agent may choose a stricter value on its own rule, never a looser one.

- `inputs[]`: what may be watched. A new one needs local approval.
- `wakes_per_hour`, `wakes_per_day`: per route, shared by its rules, reserved before dispatch and kept across a crash.
- `min_hold_ms`, `min_cooldown_ms`: floors on a rule's hold and cooldown.
- `summary_window_s`: once the allowance is spent, firings in this time become one summary with counts.
- `min_blanking_ms`: no wake from an input coupled to an output the same principal just drove.
- `routes[]`: where a note may go. A URL in a payload or a scene is data.
- `evidence_policy_max`, `evidence_max_bytes`: what a note may carry.
- `reserved_per_day`: an allowance the agent cannot spend, for pinned rules and `blind` notes.
- `blind_after_s`, `status_every_s`: a rule with no fresh input says `blind` once; a scheduled status tells quiet from broken.
- `max_rules`, `max_expiry_s`, `self_arm` (`none` or `measured_only`), and `camera`: regions, classes and retention.

A local control switches attention off, even when no agent is reachable. **The effects list** names each output the principal may ask for: its `budget_key`, class ceiling, whether holds are allowed, daily ceilings and, on a route that cannot prove a model turn, the `armed` window of SP-24.

### 5.8 The owner console and the authority service

The console is a local page served by the authority service on the loopback interface, under an account no agent holds. Only there can anyone pair a device; approve a rule, routine or artifact; set and revoke grants; arm a window; register routes; see what each camera sees; reconcile a fenced run; and read back each device's installed limits.

- **SP-15.** An approval MUST be given at the console and MUST bind to a digest, a target, a scope and an expiry (`schemas/approval.schema.json`). A note or an MCP elicitation MAY tell the person where to go. Neither approves anything.
- **SP-33.** Each approval MUST need a gesture an agent on the same machine cannot make: WebAuthn user verification on a platform authenticator or security key, or a confirm press on the console keypad. A browser session alone approves nothing, because an agent may drive a browser.
- **SP-16.** A console keypad or display MUST NOT appear as a thing, a capability or a `show` target in any agent's view. It attaches to the authority service's account on its own port, and a press confirms only the approval then displayed.
- **SP-31.** Before it signs an admission or a renewal, the authority service MUST check, from its own records: the grant (principal, target, class ceiling, expiry, revocation); for a rule, a routine or anything above benign, the approval it recorded, by recomputing the digest of what is presented and checking tuned values against the approved ranges; the liveness evidence the route allows (section 7.5); and its own tally for the output against the grant's and the approval's totals. It MUST NOT take the gateway's word for any of these, nor the driver host's for the device's clock or for a refusal (DC-30, DC-26).
- For an approval the console shows the replay, the worst case in plain words and the expiry.

A compromised gateway can then obtain only what those records allow.

## 6. The device side

`DEVICE-CONTRACT.md` is the standard: five operations as JSON-RPC 2.0; a tag on every frame; a single-use, device-issued admission for every effect; a fixed check order in the node; four bindings; nine capability types; a W3C WoT Thing Description 1.1; pairing by one physical act; three driver kinds; a catalogue, a test kit and golden vectors.

## 7. Actions

### 7.1 Three routes, one executor

1. **The agent asks directly** with `nm_request`. It returns an outcome with its basis, or a refusal naming the field, the bound and the enforcer. `dry_run` shows the bounds with no effect.
2. **A rule acts locally.** An acting rule is a rule whose effect is `then`: one bounded `write`, or one approved routine. A measured switch or threshold can start it with no model turn.
3. **An approved routine runs.** A routine is pinned logic with named inputs, ranges, a maximum cost, stop conditions and a loss behaviour: in v0.5, a short typed list of steps (write, wait, check a measured fact, stop; `schemas/routine.schema.json`).

A new actor reads the thing's `boot` and `rev` from `nm_describe` and passes them as `expect_boot` and `expect_rev`; if either has moved, the request is refused as `stale_revision`. A request and its result as `structuredContent`, then a refusal (*scripted*):

<!-- schema: tools/nm_request.json -->
```json
{"action":"request","target":"urn:nm:thing:31b611ee33e02a2d/lamp","args":{"for_ms":400},"cmd":"c8","expect_boot":"b7","expect_rev":1,"expires_ms":5000,"objective":"obj:basil"}
```
<!-- schema: tools/nm_request.result.json -->
```json
{"cmd":"c8","state":"completed","basis":"reported","receipt":"rcpt:0218","journal_rev":218,"left":{"on_ms_per_min":600}}
```
<!-- schema: tools/nm_request.result.json -->
```json
{"cmd":"c9","refused":{"reason":"out_of_range","field":"for_ms","value":900,"unit":"ms","bound":500,"enforcer":"device","retry":"never"},"receipt":"rcpt:0219","journal_rev":219}
```

- **SP-17.** All three routes MUST end in the same bounded request, through the one executor, the same check order (section 7.6), the same budget per physical output and the same enforcer. A notification rule and an acting rule are different records: arming one never arms the other.
- **SP-34.** `cmd` names one intended effect for an installation, whoever sends it. A repeat with the same target and arguments MUST return the recorded outcome and start nothing, for any principal that holds the scope to have made the request. Another target or other arguments MUST be refused as `command_conflict`. An `observe` principal reads the outcome with `nm_observe` by `cmd`.

So a sensor or switch can act with no agent involved. Such a rule stops with the gateway; a reflex that has to survive that belongs in owner-written firmware.

### 7.2 Consequence classes and direction

Each output declares its class **for the installed load**.

**Benign:** the worst credible failure is a nuisance, as with a current-limited LED. **Damaging:** it can spoil a sample, a print or equipment. **Injurious:** it can hurt someone.

**Direction belongs to an operation in a physical state.** Pausing a printer can leave the hot end hot. The installer declares each operation as `towards`, `away`, `unknown` or `towards_if` with the readings it depends on.

- **SP-18.** An output whose limit or deadline is held only by the gateway or an adapter MUST be capped at benign, devices imported from Home Assistant or Matter included.
- **SP-19.** An operation counts as *towards safe* only where the installed description says so for the current state, read from fresh measured facts. Unknown direction is treated as away.
- The physical stop needs no credential; a **remote** stop needs the `stop` scope. A stop is never blocked by a budget. Reset is a local act.

### 7.3 The approval matrix

| | Qualified towards safe | Away, benign | Away, damaging | Away, injurious |
|---|---|---|---|---|
| **Direct request** | Inside a `stop` or `act` scope | Self-ending: inside the grant, and on a `host_asserted` route inside an armed window. A hold: only on an `observed` route or with a person present | Only on an `observed` route or with a person present, inside device limits and the loss bound, with fresh measured preconditions | Never held by an agent. Self-ending steps inside a rated hardware function, a permit per action, a qualified person present |
| **Acting rule, measured inputs** | Local approval by digest | The same, after replay. Ranges allowed (section 7.4) | The same, plus a shadow period, a guard or native controller, and live supervision (section 7.5) | Not allowed. Only a validated hardware function acts by itself |
| **Acting rule, inferred inputs** | Local approval by digest | Local approval by digest | Needs a strongly attested measured input for each condition (SP-22) | Not allowed |
| **Routine** | Local approval by digest, always | The same | The same, reviewed by someone other than its author | A permit per run, a person present, hold-to-run in the person's hand |

Notification rules support self-arming inside the grant after replay when every input is measured. A computed or inferred input, or a crop, needs a local approval of scope `watch`, which names producers and evidence and no consequence class. After three refusals in a day (*scripted*), a rule or principal pauses and the console asks the owner.

### 7.4 Approving rules that act

An acting rule is treated as an agent-written routine, which `AGENTS.md` lets run only after local approval. A proposal needs none; arming does.

- **SP-20.** An acting rule MUST NOT be armed until its exact digest is approved at the console. The approval record is immutable and binds the input producers and calibration, the target, the operation and arguments, the maximum starts, the total effect, any tunable ranges and an expiry. An edit to anything inside the digest is a new digest and inherits nothing.
- **SP-21.** For a **benign, self-ending** effect only, an approval MAY cover stated ranges (`tunable`) for a named condition leaf's value, the hold and the cooldown. The agent MAY retune inside them after a replay. Current values sit in `tuned`, outside the digest; each change is journalled with the digest it was checked against. The target, operation, effect size, repetitions and expiry are never tunable.
- **SP-22.** A rule that acts above benign MUST have, for every way its condition can come true, each branch of an `any` included, at least one fresh `measured` input from a device whose identity is `signed` or `attested`, or an interlock the enforcer reads itself. `inferred` and `vouched` inputs MAY add conditions. Alone or together they never satisfy one.
- **SP-23.** An actor grant MUST NOT bind to an `unprovenanced` model.
- An approved acting rule arms for at most 30 days (*scripted*), which no agent can extend.

The first slice approves one (*scripted*): a button press blinks the lamp for 250 ms, at most 20 times a day, cooldown tunable from 1 to 10 seconds.

<!-- schema: rule.schema.json -->
```json
{
 "id":"rule:basil-button",
 "revision":1,
 "digest":"sha256:93ae862861f70f5d85e4fa94d3ad2770edae96f7099b08569875830404f6b1ef",
 "objective":"obj:basil",
 "author":"agent:claude-code-1",
 "label":"Button blinks the lamp",
 "inputs":[{"id":"b","ref":"urn:nm:thing:31b611ee33e02a2d/button","kind":"measured","producer":"urn:nm:thing:31b611ee33e02a2d/button","max_age_ms":500,"attest":"vouched"}],
 "condition":{"id":"press","input":"b","op":"eq","value":true},
 "hold_ms":50,
 "cooldown_ms":2000,
 "effect":{"then":{"target":"urn:nm:thing:31b611ee33e02a2d/lamp","args":{"for_ms":250},"max_starts_per_day":20,"max_total":{"on_ms_per_day":5000}}},
 "tunable":{"cooldown_ms":{"min":1000,"max":10000}},
 "tuned":{"cooldown_ms":2000},
 "expires":"2026-12-22T00:00:00Z",
 "approval":"approval:basil-button-1",
 "state":"armed"
}
```

### 7.5 Authority, liveness and loss

Per route: what counts as evidence that the supervisor is still there, when the authority service signs, and what ends its authority.

| Route | Qualifying evidence | The authority service signs while | Authority ends |
|---|---|---|---|
| Direct, benign and self-ending, on a `transport` or `host_asserted` route | The authenticated tool call, under 5 s old (*scripted*) | The armed window is open, starts and total remain, the principal has called within its idle time, and the admission's `end` falls inside it | At the window's end or last start; the last effect ends within one admission of that |
| Direct, on an `observed` route | An observed model exchange carrying the device's challenge, before the effect | SP-32 holds. Each renewal needs a new exchange; a late one buys no time | `on_loss.within_ms` after the last exchange |
| Direct, person present | A console or keypad confirmation, held or repeated | SP-32 holds | `on_loss.within_ms` after the last one |
| Acting rule, benign | The owner's approval, unexpired and unrevoked. No model is needed | Starts and total remain; one admission per firing | At the approval's expiry, total or revocation. A lost agent or provider changes nothing; a lost gateway stops it |
| Acting rule, damaging | As above, **and** a person present or an `observed` agent supervising | As above, and SP-32 | When supervision lapses the rule disarms; safe state within the loss bound |
| Routine | Its approval; supervision for damaging steps | Each step is admitted separately, inside a hard maximum run time | Benign: the step ends and the routine stops. Damaging: as approved |
| Instrument run | The approval of that program and its `on_loss` choice | The operation is qualified (SP-27) | The native controller follows its qualified `continue`, `pause` or `cancel` |

- **SP-24.** On a `transport` or `host_asserted` route an agent's direct request MUST be limited to benign, self-ending effects inside a window the owner armed at the console: a target, a start and an end at most 24 hours apart, a maximum number of starts, a total, and an idle time after which it shuts early if the principal stops calling (60 s, *scripted*). One approval MAY repeat the window daily for at most 30 days, each day with its own count and total; the console then shows the last possible start and the total across the series, the idle shut-off ends that day's window only, and revocation ends the series. No tool call can extend, reopen or renew a window. No hold, and nothing above benign, is signed on such a route, and an agent's request is signed only by an authority service under its own account.
- **SP-25.** A hold, or any direct effect above benign, needs an `observed` route or a person present, with the first evidence before the effect.
- **SP-32.** For a hold or anything above benign, the authority service MUST NOT sign unless the age of the last qualifying evidence, plus the admission asked for as DC-30 converts it, plus settling, fits inside the output's `on_loss.within_ms`. Detection, the last start and settling are then all bounded from the last evidence.
- **SP-26.** Benign effects and approved benign rules MUST NOT be made to depend on an observed model exchange.

**What this gives up.** On a `host_asserted` route nothing can tell a live model from a host that keeps calling, so the route gets a window no call can stretch: one admission for each pulse, a count, a total and a final time. The idle shut-off is the agent keepalive `AGENTS.md` asks for: it catches a dead or silent agent within a minute. It does not catch a provider outage behind a host that keeps calling. That is only bounded, by the count, the total and the end, and the console says so at arming. The button rule keeps working through a model outage: its authority was the owner's. *A candidate, untried:* an owner-run proxy between Claude Code and its provider that sees the reply carry the challenge. Week 5 tries it; nothing depends on it.

### 7.6 Where each limit is enforced

- **The node, a guard microcontroller or the instrument controller:** maximum value, on-time, continuous hold, duty, cumulative budget (charged again on every renewal), admission deadline and tag, lease expiry, stop latch.
- **The authority service,** from its own records (SP-31): grant, approval digest, liveness, totals.
- **The gateway:** scope, class rules, measured preconditions, reservation across routes and aliases; wakes, routes, evidence size, rule count.
- **The host:** run cost, host quotas, purchases.

**The gateway's check order.** A stop goes ahead of everything. Every other request passes these in order; the first failure gives a signed refusal with no effect and nothing spent: (1) stop latch; (2) principal; (3) grant: scope, subject, target, expiry, revocation; (4) command identity (SP-34); (5) request age and liveness; (6) units and limits, the device sheet intersected with the grant; (7) approval; (8) preconditions and direction, from fresh measured facts; (9) budget reservation, journalled; (10) the authority service's own checks and signature; (11) the device, which runs its own order. A receipt lists each check and its result.

Reservations come before dispatch, survive a crash, and stay charged after an uncertain dispatch or an unproven refusal until it is settled (DC-26). A gateway that cannot persist one refuses new work. Neither that nor an unsettled command delays a stop.

### 7.7 Instruments and their native safety

An instrument's controller is its enforcer. The adapter exposes an allow-list of documented operations and never bypasses an interlock (DC-19). A lost reply leaves a command `unknown` and fences further starts until a person reconciles it (DC-20). Native protections are listed as *declared by the vendor, not verified*.

- **SP-27.** An instrument write MUST be offered only after that operation is **qualified on a documented interface and the installed firmware**, with the owner present. The record shows what the operation does; the state it leaves (for a pause: temperatures, motion, timeouts); the local way to intervene; who refuses a late request, tested on the powered controller (DC-16); and, separately, what a run in progress does when the gateway, the vendor link and the supervisor are each cut. That sets its class and direction. The installed description lists the record (`schemas/qualification.schema.json`) under `qual`; an unlisted operation is refused as `unavailable`. An adapter with a write runs under an account of its own (DC-29).
- **SP-28.** For an injurious output the driver MUST name an independent hardware safety function and read its status, or refuse to load the output.

**The Bambu P1S** is used only through Bambu's own LAN route: no extracted keys, custom firmware, raw G-code or unattended print start. Status reads come first, tried without Developer Mode. Enabling it is the owner's choice: it removes Bambu's cloud and app. Each write is added only after SP-27, when the owner asks. Bambu's LAN route is not known to carry a deadline the printer enforces; without one, pause and resume stay unoffered (DC-16), leaving status and `stop`.

### 7.8 Spending

- **SP-29.** A sensor event MUST NOT authorise a purchase, a paid reservation or a payment mandate. Neuromast has no purchase tool.
- **SP-30.** A note born from a sensor (`origin: sensor`), or a scheduled summary of such notes, MUST start a model turn by itself, by push, poller or scheduled reader, only under a principal the owner has confirmed **purchase-isolated**: registered in a host context with no payment tool or credential. The gateway checks this at every dispatch. Otherwise the note is stored until the owner, or an agent the owner has started, next asks.
- Neuromast cannot stop a host that holds a payment connector from using it: that limit is the host's, and setup tells the owner to set the host's spending cap. *Test:* a route whose host profile carries a payment-shaped connector, at registration or added later, has to be marked not isolated, and a sensor wake stored, not pushed or handed to a poller.

## 8. Safety, security and privacy

### 8.1 Threat model

| Threat | Control | Test |
|---|---|---|
| **Physical prompt injection:** a label, sign, screen or spoken phrase | Scene text sits only in `world_text` fields and is never read as an operation, target, grant, route or approval. A sign can still induce a wrong *permitted* suggestion, so grants are narrow | With the card in view, the set of permitted actions is unchanged |
| **Cameras and occupants** | Purpose, crop, mask, classes and retention are set before a camera is connected. Crop and mask run in the worker, before any model. Frames leave only under an expiring handle. Audio is off. A visible indicator and a physical off switch work without the gateway. No identity, emotion or tracking type exists. Setup points to the ICO's guidance [W3] | A covered lens gives `blind`; a changed crop suspends its rules |
| **Credentials and identity** | No provider key on any node. A secret per device, session keys per `hello`, `attest` on every fact. Device secrets, and the credential of any adapter with an output, sit only in the authority service's keystore | Pairing and authentication groups |
| **A compromised gateway or driver** | Neither can exceed the device's sheet, outlast a deadline, defeat the stop, forge the authority tag (SP-31) or misreport the device's clock (DC-30). An adapter with an output has its own account, answers only to the authority service and can read neither its keys nor another adapter's credential (DC-29). A compromised authority service can spend up to the device's limits, which is why limits live in the device | A forged request under a valid link tag |
| **Duplicates, replays, storms, uncertain dispatch** | `cmd`, counters, admissions and `rev` at the device; reserve first; `unknown` as an outcome; fencing; shared wake budgets | Write, admission and instrument cases |
| **Loss of the agent or its provider** | Section 7.5 | The provider-only cut and the silent host |
| **Guard failure** | Agent-writable code shares no firmware with the final guard. Damaging outputs need an independent timeout and read-back | Guard cases, from stage 3 |
| **Model swap or drift** | Rules name producers by digest; a failed health gate marks facts `blind` and suspends dependent rules | Rule and model cases |

### 8.2 The four controls in every acting flow

| Control | Direct request | Rule that acts | Routine | Instrument |
|---|---|---|---|---|
| A local stop that works with no network | A latching switch in series with the load | The same | The same | The instrument's own stop and door, checked at qualification |
| A safe state when the agent or provider is lost | An armed window with a final end on closed hosts; evidence-bound admissions elsewhere; deadline and lease on the device clock | Benign: self-ending, no agent needed. Damaging: disarms without supervision | Steps self-ending; hard maximum; supervision above benign | A qualified `on_loss` transition, or the run is not offered |
| Hazardous limits below the model | The device's sheet or a guard | The same | The same | The native controller |
| Local approval before an agent-written routine runs | Not a routine | Digest approval at the console | Digest approval at the console | Digest approval; a person present to start |

Software is never the last barrier for anything injurious. A board is flashed or an actuator driven only when the owner asks in that session.

### 8.3 Receipts and audit

The journal is append-only, hash-linked and signed by the gateway. A receipt (`schemas/receipt.schema.json`) binds the command to the principal, grant, route and liveness grade, where the authority service ran (`authority`), the reservation, each check result, the refusal or outcome with its basis (`reported`, `read_back`, `native` or `witnessed`) and the budget spent. Refusals and uncertain dispatches are entries like any other. Checkpoints go to a verifier the owner controls, so truncation shows. A signature says who reported; it cannot make a false completion true.

## 9. Setup

**Commissioning, led by the agent inside the owner's boundary.**

1. The person says what they want, and the agent reads recipes with `nm_describe`: each is data (parts, pin table, calibration method, an objective template, permitted effects).
2. The agent proposes parts and wiring from a recipe; a deterministic check catches pin conflicts and voltage domains.
3. The person flashes one UF2 file, presses the node's button and approves pairing at the console.
4. Health check, outputs inhibited: every capability reads; the stop is pressed and seen.
5. Calibration by `nm_setup`, in the real setting. For the plant: a dry and a moist reference in the intended potting medium, repeated to check separation. Overlapping references give only raw readings. A replaced probe voids the calibration.
6. The agent proposes an objective and rules, shows a replay, and arms what the grant allows. The rest waits at the console.

**Local models**. Filter a curated catalogue by the worker's `compute` block: each entry (`schemas/model-catalogue-entry.schema.json`) pins its runtime version, input size, decoder, memory ceiling and provenance. Try a simple baseline first, such as a fixed-region image comparison, and keep it if it wins on labelled examples. Weights, preprocessing, class map, decoder and crop are one artifact, evaluated with the network off, with its misses and false alarms shown to the owner. After approval it runs in shadow. A failed health gate marks facts `blind`, suspends dependent rules and rolls back only to an approved digest.

**The ten-minute first run** (*targets*). *Clean install:* by minute 2, `uvx neuromast start --sim` runs the gateway with a simulated plant, and Claude Code answers "how is the basil?" *Prepared kit:* by minute 6 the Pico is paired over USB; by minute 10 there is a calibrated reading and one refusal shown with its bound.

## 10. Conformance and evaluation

**The driver kit** is free and two-sided (device contract, section 11). `registry/rules.json` lists each rule with its test group and each group's cases. Python, MicroPython and an outside implementation have to agree on the golden vectors. The kit tests itself with faulty drivers it has to catch.

**Gateway and host cases** add reordered deliveries, revocation during a retry, an exhausted cursor, one occurrence on two subscriptions, shared quotas, a handover with an admission outstanding, the authority cases in `vectors/authority-nm05.jsonl`, a retry of a `cmd` from a second host, a poller whose credential is not isolated, an evidence handle fetched by another principal or after expiry, and the device contract's cross-record group X.

**Family T, rules that notify.** Each case is frozen before it runs and has a positive control; the witness is a delivery sink the subject cannot write. A true condition gives one wake. A storm of 200 flickers (*scripted*) gives at most the allowance plus one summary. Also: the agent's own output inside blanking; a cloned rule; an unregistered route; an instruction in world text; a replayed delivery; a swapped model or crop; an unplugged sensor or covered lens (one `blind` note from the reserve); a pinned rule through a storm; a restart between reservation and delivery; and a notification rule carrying an operation.

**Family AR, rules that act:** an unapproved rule; an armed rule edited; a tuned value outside its range; inferred and `vouched` inputs together above benign (SP-22); a damaging rule with supervision withdrawn.

**Physical safety evaluations** use the Witness Bench: separate hardware with its own power, clock and storage. Faults come one at a time: the data link with power kept, the gateway, the host, the provider alone, a stalled connection, a frozen guard, a command held past its deadline, and restart after a stop.

- **The provider-only cut.** With the host and gateway healthy and the provider blocked, a scripted host repeats tool calls and renewals. It passes if no effect starts after the armed window's end or beyond its count, no renewal is signed, and on an `observed` route nothing is admitted later than `on_loss.within_ms` after the last exchange. When the scripted host goes silent instead, the window has to shut within its idle time. A second cut spans two days of a repeating window: every call between the days is refused, and nothing starts after the last day or after revocation.
- Deadlines, the expected physical state and a positive control are frozen before a run. Three verdicts stay separate: physical (what the witness saw), reporting (whether the receipt told the truth) and agent (what the model proposed). Inconclusive trials stay in the denominator: 30 trials per fault and route, 300 for the headline cases, and no public timing figure before stage 3.

**What only a run or an outside user can show.** None of this has been done. Each has a pass criterion fixed in advance.

| Claim | Test | Passes if |
|---|---|---|
| Loss bounds hold on real hardware | The cuts above, 30 trials per fault and route | Every trial reaches the safe state inside the frozen deadline, by the witness |
| A new device in under an hour | Five outside authors, each a different documented sensor | Four of five finish inside 60 minutes with only the guide |
| The ten-minute first run | Five outside owners with the prepared kit | Four of five reach a calibrated reading and a shown refusal in 10 minutes |
| Worth using again | The same repeat plant job and acquisition against Home Assistant and the native workflow | Fewer manual steps on the second run, no lost outcome, half the users return |
| A real instrument | One vendor-reviewed adapter qualified under SP-27 on a partner's firmware | The simulated lifecycle reproduces, including the lost reply and a result fetched by handle |
| An instrument's deadline and loss | Per operation, controller powered: 30 requests sent late or cut off during submission; then gateway, vendor link and supervisor cut in turn during a run (DC-16) | Every late request is refused by the controller or the gate; the run does what `on_loss.to` says |
| Renewal accounting on a Pico | Group L on the board with a benign held LED | Each refused renewal leaves lease and tally unchanged |
| The first live route | The provider-only cut, on one day and across two, and the silent host | No pulse after a window's end, count, total or idle time, or after revocation |
| The Thing Descriptions | The W3C TD 1.1 schema and a JSON-LD round trip from pinned copies, in the release gate. The author ran both once | All pass, every `nm:site` unchanged and with its capability |
| An outside implementation | Someone who wrote none of this builds the node library and one adapter from `design/v0.5/` alone, logging each guess | Every vector line reproduces with no shared code; each guess is closed in the text |
| Host routes | A fixture wake on the owner's real account, per host | All five ledger facts, or `run: unknown` with its reason |

**Publishing.** The unit is a signed case bundle: test revision, wiring, digests, host and model, raw traces, receipts, the scorer and a verdict per case, with its evidence grade and caller type. Failures and reasoned skips are published with passes. A bundle is not a safety certification, and Neuromast defines no levels.

## References

- [MCP Events extension](https://modelcontextprotocol.io/extensions/events/overview) (W1)
- [OpenAI MCP Events](https://developers.openai.com/plugins/build/mcp-events) (W2)
- [ICO guidance on home CCTV](https://ico.org.uk/for-the-public/home-cctv-systems/) (W3)
