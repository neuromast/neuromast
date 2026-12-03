# Neuromast v0.5 draft device contract

This document defines the messages exchanged by a gateway and a node. Read the [gateway specification](SPEC-v0.5-draft.md) for the MCP interface. Wire examples and targets are scripted.

## 1. Parts

- **Node.** Anything that speaks this contract: firmware, a Linux service or an instrument adapter.
- **Enforcer.** The part that owns the final output and its limits: the node's fixed firmware (benign), a separate guard microcontroller (damaging), the instrument's controller, or a rated hardware function (injurious).
- **Driver host.** The gateway process that holds the link to a node, with the link key only. It relays `challenge` and `write` and never sees the pairing secret or the authority key.
- **Authority service.** A separate gateway process, under its own operating-system account on the same Mac or Pi. It alone holds each node's pairing secret and authority key, the owner's grants and the approvals. It signs one admission at a time, and only after **its own** checks pass (specification, SP-31). It also starts every `stdio` node that has an output, each under an account of its own (DC-29).

**DC-1.** One physical output MUST have exactly one enforcer and one authority service. Aliases resolve to it.

## 2. Operations and messages

### 2.1 The message

Messages are JSON-RPC 2.0 requests, results, errors and notifications (https://www.jsonrpc.org/specification), without batches (`schemas/message.schema.json`; `message-stdio.schema.json` for `stdio`). An error's `id` is `null` only when a parse error hid the request id.

Identifiers, each with one job:

- `id`: one request; matches a reply.
- The frame counter: one direction of one session; replay and gap detection.
- `boot`: one power-up of the node, as a stored counter or 8 random hex characters. Admissions die with it.
- `seq`: sample order and gaps within a boot (after Sparkplug).
- `tick`: milliseconds on the node's clock since boot, an unsigned 32-bit count that wraps. Sums are taken modulo 2^32, and two ticks are compared by their difference modulo 2^32, read as signed; so every duration and budget period is under 2^31 ms. Age without a wall clock.
- `cmd`: one intended effect, chosen by the gateway and journalled before dispatch.
- `rev`: the node's control revision within a boot, which refuses a decision made against an earlier state. Pairing, accepted writes, stops, latch resets, the end of a lease and configuration changes raise it. Reads, renewals and completions do not.
- `nonce`, `end`: one admission (section 3).

### 2.2 The five operations

Each is typed in `schemas/methods.schema.json`.

| Method | Params | Result |
|---|---|---|
| `describe` | `{}`, or `part` | `model`, `fw` and `manifest` (digests), `rev`, `refs[]`. With `part`: `manifest`, `part`, `of` and `b64`, up to 1024 manifest bytes |
| `read` | `refs[]`, or `cmd`, or `handle` and `part` | For refs: `boot`, `seq`, `tick`, `pack` and, where needed, `claims[]`, `captures[]` and `unknown[]`. For a command: `cmd`, `state`, `basis`, and `native`, `result` and `settling_ms` where they exist. For a handle: `handle`, `part`, `of` and `b64` |
| `write` | `ref`, `args`, `cmd`, `rev`; then `dry: true` (with `ttl_ms` to preview a hold), or `adm` and `auth` | `cmd`, `state`, new `rev`, `until` or `lease_end`, and `left`, `rb` (read-back) and `native` where they exist; `basis` with a finished state; `dup: true` on a repeat. A dry run answers `cmd` and `dry` |
| `stop` | `scope` (a stop domain or `all`), `cmd` | `cmd`, `latched`, `state` (`safe`, `stopping` or `not_reached`), `basis`, new `rev` |
| `health` | `{}` | `boot`, `tick`, `rev`, `latched[]`, `faults[]`, `interlocks`, `left` (budgets), `leases[]`, `inhibited[]`, `fw`; `compute` on Linux workers. It carries no authority |

**Digests** are `sha256:` and 64 lower-case hex characters everywhere. A manifest's digest is the SHA-256 of its exact bytes as shipped. The gateway finds the bytes in an installed package or asks with `describe {part}`; a node too small to hold them answers `unsupported`.

**A reading the node cannot make.** `pack` is a SenML pack (RFC 8428) with nothing added and no base names: each record has a name and exactly one of `v`, `vb` or `vs`. SenML cannot say "no value", so such a sensor is left out of `pack` and named in `unknown[]` with a reason: `open_circuit`, `no_response`, `out_of_range`, `warming_up`, `blind` or `fault`.

**Readings that are not SenML values.**

- A `detect` reading goes in `claims[]`: the name, the `frame` tick, the `model` digest and one item per fixed region, with `cls`, `score`, an optional `count` and `cov`, the fraction of the region in view. A region seen less than the manifest's `min_cov` carries `why` (`occluded`, `dark`, `blurred` or `out_of_view`) and no class.
- A `capture` reading goes in `captures[]` as a `handle` with `bytes`, `digest`, `media`, its `frame` tick and an `expires` tick. The bytes, cropped and masked in the worker, come by `read` with `handle` and `part`. A `run` result with a `handle` is fetched the same way, so a second agent needs no vendor software. A node's handle (`ev:`) is known only to the gateway, which hands an agent one of its own (`evd:`), good for one principal.
- A `show` is an output: a `write` whose `msg` names one of the manifest's fixed messages. No free text reaches a display.

**DC-25.** Every name asked for MUST appear exactly once: in `pack`, `claims[]` or `captures[]` with a fresh value, or in `unknown[]` with a reason. A node MUST NOT repeat an earlier value for a sensor it cannot read now. `report` follows the same rule.

Command states are `accepted`, `running`, `completed`, `failed`, `cancelled` and `unknown`; a refusal is an error, not a state. `basis` says how the state is known: `reported` (the controller's word), `read_back` (a sensor on the load agrees) or `native` (the instrument's record). A node never says `witnessed`: only the gateway adds it, after joining independent evidence. `unknown` has no basis, in a reply, an event, a receipt or a tool result; `completed`, `failed` and `cancelled` always have one.

### 2.3 Session methods and notifications

| Method | Direction | Purpose |
|---|---|---|
| `hello` | gateway to node | Starts a session: `v`, `thing`, the gateway's nonce `ng` and receive limit `rx`. The node returns `v`, `boot`, `ng`, its nonce `nd`, `rx`, `tick` and `cmds`, its command-table size. No nonces on `stdio` |
| `pair` | gateway to node | `v`, `thing`, `s`. Accepted only inside a pairing window (section 7) |
| `challenge` | gateway to node | Asks for an admission for one `ref` and `cmd`, with a wanted `ttl_ms` and the authority service's nonce `an`. Returns `nonce`, `boot`, `rev`, `now`, `end` and `proof` (section 3.3) |
| `renew` | gateway to node | Extends a hold: `ref`, `cmd`, `rev`, `adm`, `auth`. Returns `cmd`, the new `lease_end` and `left` |
| `report` | node, unasked | The result of a `read` of refs, at the capability's period |
| `event` | node, unasked | `kind`: `command` (a state change), `lease` (a hold ended: `lease_expired`, `replaced`, `interlock` or `stop`), `stop` (the local stop was pressed or reset) or `fault` |

### 2.4 Arguments and their canonical form

`args` is a flat object of at most 8 members. Names match `^[a-z][a-z0-9_]{0,23}$`. Values are 32-bit signed integers, booleans, or tokens matching `^[A-Za-z0-9_.:-]{1,48}$`. Quantities are scaled integers with the unit in the name (`for_ms`, `level_mv`). A repeated name is a bad request. *Reason:* a microcontroller forms the authority tag with no canonicaliser and no floating point.

The **canonical form** sorts names by byte value and writes each member as `name=i:<decimal>`, `name=b:1` or `name=b:0`, or `name=s:<token>`, joined by `&`. Integers have no plus sign and no leading zeros. The type letter keeps `1`, `true` and `"1"` apart. Empty `args` give the empty string.

### 2.5 Errors

Malformed JSON, unknown methods and bad params use the JSON-RPC codes. A refused request uses code −32000 with this `data` (`schemas/refusal.schema.json`):

- `reason`, one of `unsupported`, `unpaired`, `auth_failed`, `denied`, `out_of_range`, `bad_unit`, `over_budget`, `stop_latched`, `expired`, `stale_revision`, `command_conflict`, `prereq`, `interlock`, `busy`, `fenced`, `inhibited`, `unavailable`, `fault`;
- `field`, `value`, `unit`, `bound`: what was asked and the limit it met;
- `enforcer`: who refused;
- `native`: the instrument's own `code` and `text`, treated as text from the world;
- `retry`: `never`, `later` (with `retry_after_ms`), `new_admission`, `after_local_reset`, `after_reconcile` or `after_owner`;
- `dry: true` on the refusal of a dry run;
- `boot`, `rev` and `proof` on the refusal of a live `write` (DC-26).

**DC-13.** Every refusal MUST carry `reason`, `enforcer` and `retry`, and a refusal for a bound (`out_of_range`, `over_budget`) also `field`, `value` and `bound`. The gateway uses the same shape and passes a node's refusal to the agent unchanged. A lost reply is not an error: the command is `unknown` until `read` by `cmd` settles it (DC-26).

## 3. Authority: the node's checks, admissions, holds and loss

### 3.1 The check order for a write

A node applies these steps in order; the first that fails decides the answer.

1. The line fits `rx`, its tag verifies and its counter is higher than the last accepted. A frame with counter 1 is also tried against a pending session's key (DC-23). *Else dropped, no reply.*
2. JSON-RPC shape, method and params, with no repeated name. *Else −32700, −32601 or −32602.*
3. If `cmd` is already in the command table: with the same `ref` and canonical `args`, answer the recorded outcome with `dup: true` and stop here. *Else `command_conflict`.*
4. `ref` exists and is an output. *Else `unsupported`.*
5. Neither the node nor this output is inhibited (pairing window open, tally lost, fault). *Else `inhibited`.*
6. No stop latch on the output's domain. *Else `stop_latched`.*
7. `rev` equals the node's. *Else `stale_revision`.*
8. Argument names, types and units, then values, durations and continuous on-time against the sheet. Continuous on-time runs from `on_since`, when the output last left its safe state, to the `end` asked for; a new `cmd` does not restart it. *Else `bad_unit` or `out_of_range`.*
9. For a write above the safe value: each interlock the output names reads `closed` (`open` and `unknown` both fail), and prerequisites the node can read are true. *Else `interlock` or `prereq`.*
10. The budget covers the whole effect: a pulse's duration, or a hold up to the admission's `end`. A dry run of a hold previews `ttl_ms`, or `max_window_ms` if none is given. Time is charged to the budget period it falls in; an effect across a boundary needs room in both. A write of the safe value costs nothing. *Else `over_budget`.*
11. The output is free, or held (the write then replaces the hold), or a `run` whose state allows the operation (section 8), and the command table has room. *Else `busy`.* A dry run answers here, with nothing recorded.
12. `adm` matches the unused admission issued in this session for this `ref` and `cmd`. *Else `expired`, `retry: new_admission`.*
13. `auth` verifies, on bindings that carry it. *Else `auth_failed`.*
14. The whole effect with its settling ends before `end` on the node's clock; for a hold, now is before `end`. *Else `expired`.*
15. **Commit**, in one step: spend the nonce, record `cmd` with its `ref` and canonical `args`, charge the budget, raise `rev`, end a replaced hold (`on_since` stays unless the output is now safe), energise, reply.

`renew` runs steps 1 and 2, then checks that `cmd` names a live hold on `ref` (*else `expired`*). It goes on through steps 5 to 7; step 8 for the new `end`, which is later than `lease_end` and within `max_hold_ms` of `on_since`; step 9; step 10 for the added time only; and steps 12 to 14. It commits by spending the nonce, charging the added time and moving `lease_end`. A refused renewal changes nothing.

`challenge` runs steps 1, 2, 4, 5 and 6. `stop` runs steps 1 and 2 only.

### 3.2 Rules

- **DC-2.** A node MUST start with every output in its safe state and MUST return there on reboot, brown-out, lease expiry and `stop`.
- **DC-3.** After pairing, every frame in both directions MUST be authenticated on every binding that leaves the machine (section 4). A frame that fails, or does not raise the counter, MUST be dropped without effect. A paired node answers only two untagged lines: the bare probe, and a `pair`, which it refuses (sections 4 and 7).
- **DC-4.** A live `write` MUST be refused unless it passes every step of section 3.1.
- **DC-22.** A node MUST apply the checks in that order and answer with the first failure. Only step 15 spends a nonce, records a `cmd`, charges a budget or changes `rev`.
- **DC-5.** A node MUST refuse any value, duration or cumulative budget beyond its own limits sheet. Nothing sent over the wire can raise the sheet.
- **DC-6.** A repeat of a recorded `cmd` with the same `ref` and canonical `args` MUST return the first outcome, marked `dup`, and cause no second effect. The same `cmd` with another `ref` or other `args` MUST be refused as `command_conflict`.
- **DC-7.** `write` with `dry: true` MUST run steps 1 to 11 and MUST NOT reserve budget, record the `cmd` or touch the output.
- **DC-8.** `stop` MUST be accepted from any authenticated session with no admission, MUST pre-empt queued work, void its domain's unused admissions, and latch. A latch MUST NOT be reset over the wire.
- **DC-9.** A held output MUST end on the node's clock at `lease_end`, and at once if an interlock it names leaves `closed` or a fault it depends on appears: the node keeps reading them for the whole hold. A self-ending effect ends the same way. Nothing is refunded, and neither reconnection nor the interlock closing again revives it.
- **DC-10.** A node that cannot reconstruct a budget tally after a reboot MUST treat that budget as spent until one full period has passed on its clock, and MUST report `inhibited: ["budget_lost"]` meanwhile. Periods are counted on from boot, and do not restart when `tick` wraps.
- **DC-11.** The command table holds at least `cmds` entries (8, *scripted*, for a Pico). A node evicts the oldest finished command first and never a running one; with no room it answers `busy`, though never to a `stop`. A query for an evicted command, or one from an earlier boot, MUST answer `unknown`.
- **DC-28.** A stop latch MUST survive a reboot and a power cut: the node stores it, or boots with that domain latched. Clearing it is a local act.
- **DC-26.** The gateway MUST journal a `cmd` as dispatching before its `write` leaves, and MUST settle it before it sends another write or admission request for that output. A `stop` is never held back by this, nor by reconciliation. There are three cases.
  - *Refused before commit.* The driver host holds the link keys, so a refusal alone shows nothing. A node with an authority key answers a refused live `write` with its `boot`, its `rev` and a `proof` (section 3.3). The authority service MAY sign a fresh admission for the same `cmd` only if that proof verifies for the admission it signed, in the same `boot` and with the admission's own `rev`: nothing has then been committed since it was issued. A command it gives up keeps its reservation until that admission is dead by DC-24's test. On `stdio` the service holds the pipe and needs no proof.
  - *Uncertain:* no reply, a restart while dispatching, or a refusal without such a proof. The gateway reads by `cmd`, and a recorded outcome settles it. If the node answers `unknown`, as it does after a reboot, the command stays `unknown`: it MUST NOT be sent or admitted again, and its reservation stays charged until a full budget period has passed on the device or a person reconciles it. A new attempt is a new `cmd`.
  - *Renewal.* A live hold takes a fresh admission for its own `cmd`, which only `renew` can use. A lost reply to a `renew` is settled from `health`, whose `leases[]` gives each hold's `lease_end`.
- **DC-12.** A node MUST discard an over-long line up to the next line feed and MUST discard a line not finished within 500 ms of its first byte (*scripted*), without delaying a stop, an interlock or a lease's end.

### 3.3 One admission, one effect

1. The gateway reserves the worst-case cost against the physical output and journals `cmd`.
2. The authority service runs its own checks, then sends a `challenge` through the driver host with `an`, 8 fresh random bytes of its own. The node returns a fresh `nonce` of at least 8 random bytes (16 hex characters), `end = now + min(ttl_ms, max_window_ms)` and `proof`. The deadline is fixed now, on the node's clock: a write delayed in a queue gains nothing.
3. The authority service computes `auth`: the first 16 bytes of HMAC-SHA-256 under the authority key, in lower-case hex, over these nine lines joined by single line feeds with none after the last: `nm05 auth`, the thing id, `boot`, `nonce`, `end` in decimal, `cmd`, `ref`, `rev` in decimal, and the canonical `args`.
4. `write` carries `adm: {nonce, end}` and `auth`. The node runs section 3.1.

**Time the authority service can trust.** `proof` is tagged like `auth`, over ten lines: `nm05 chal`, the thing id, `boot`, `an`, `nonce`, `rev`, `now`, `end`, `ref` and `cmd`. The driver host holds no authority key, so it can neither alter `now`, `end` or `rev` nor replay an old reply.

**Proof of a refusal.** `proof` on a refused live `write` is tagged like `auth` over nine lines: `nm05 refuse`, the thing id, `boot`, the write's `adm.nonce` and `adm.end`, `cmd`, `ref`, the node's `rev` and `reason`. It shows the write started no effect.

- **DC-30.** The authority service MUST verify `proof` before it signs, and MUST time the exchange on its own clock, from sending `an` to receiving `proof`. It refuses to sign if that took more than 1 s (*scripted*). It takes the admission's length as `(end − now) mod 2^32`, refuses one over the sheet's `max_window_ms`, and takes the admission to end no later than its receive time plus that length × 1.01, rounded up; the 1% covers drift (*scripted*). That converted length is what every liveness check uses (specification, SP-32).

**What ends an admission:** use, `end`, a newer `challenge` for its output, a reboot, a confirmed new `hello`, a `stop` on its domain, or any change of `rev`.

**Holds.** A held output (`switch`, `level`) is a `write` whose lease ends at the admission's `end`, returned as `lease_end`. To extend it the gateway takes a fresh `challenge` for the same `ref` and `cmd` and sends `renew`, tagged like `auth` over eight lines: `nm05 renew`, the thing id, `boot`, `nonce`, `end`, `cmd`, `ref` and `rev`. The second label means a write tag can never be replayed as a renewal. The node charges the added time and applies its sheet again (section 3.1), so no chain of validly signed renewals or replacements passes the cumulative budget or `max_hold_ms`.

**Changing or ending a hold early.** The gateway sends a `write` to the same `ref` under a new `cmd`. It passes the same checks and replaces the hold: the old `cmd` ends as `cancelled`, with an `event` saying `replaced`. An output that stays on keeps its `on_since`. Writing the safe value ends the hold and charges nothing; the replaced lease is not refunded.

- **DC-14.** A node MUST NOT issue an admission or a lease longer than its sheet's `max_window_ms`, and the sheet of a held output MUST carry `max_hold_ms` or a cumulative budget. An installed description MUST NOT promise a loss bound the device does not enforce: `on_loss.within_ms` is at least `max_window_ms` plus `settle_ms`. For a `run` output, `within_ms` bounds when a submitted operation can still take effect, and `on_loss.to` (`continue`, `pause` or `cancel`) is what the controller, as qualified, then does with a run in progress.
- **DC-15.** A self-ending effect that cannot finish, with its settling, inside one admission MUST be refused. A longer effect is a hold. So the last moment any output can still be on is the last `end` the node issued.
- **DC-24.** Before an output passes to a new holder, or a grant on it is revoked, the authority service MUST know, without relying on the driver host, that every admission and lease it signed for that output is dead at the device. For a lease it waits until `lease_end` has passed, by DC-30's conversion; a write of the safe value ends the effect sooner. For an unused admission it waits in the same way, or verifies the `proof` of a newer `challenge` for that output that shows a new `boot`, or the same `rev` as the admission: only then was the admission replaced unused. If `rev` has risen it may have been used first, and the service waits out its `end` and settling. The successor is enabled only afterwards. A confirmed `hello` also voids every unused admission, but the driver host holds its keys, so it is not that evidence.

**Linux and adapter nodes** on `stdio` carry no `auth` and no `proof`, and answer `challenge` from their own clock: their boundary is the operating-system account.

**DC-29.** A `stdio` node with any output MUST be started by the authority service, under an account of its own that neither the gateway nor another node can use. That account MUST NOT be able to read the authority service's keys, grants or approvals, or another node's credential: it is handed only its own vendor secret (section 8). The gateway's reads pass through unchanged. `challenge`, `write` and `renew` come only from the authority service, after its own checks. A node with no output is started by the driver host.

**DC-16.** An adapter MUST NOT submit to the instrument unless its `now` plus the sheet's `apply_ms` is before `end`. That bounds submission only, so each output on an adapter declares in `nm:admit` who stops a late effect:

- `native`: the request carries a not-after time or sequence that the instrument's controller enforces;
- `gate`: an independent gate on the final enabling path shuts at `end`. A gate on the link, upstream of the controller's own queue, cannot recall a request already inside it and counts as `submit`;
- `sync`: the vendor transport has no store-and-forward, and each request was seen applied within `apply_ms` or not at all;
- `submit`: anything else.

`sync` and `submit` are capped at benign, as is any output whose limit is held only by the gateway or an adapter (specification, SP-18): a delay that was observed is not a deadline that is enforced. Above benign an output needs `native` or `gate`, qualified (SP-27).

*Two tests on the powered controller, neither yet run,* are in the specification, section 10: late application, and loss during a run. A cut during submission leaves the command `unknown` and the output fenced (section 8).

## 4. Transport bindings

Four bindings. A vendor interface (MQTT, HTTP, OPC UA, SiLA 2, SCPI) sits behind an adapter that speaks `stdio`. BLE, CBOR and encrypted microcontroller links are later bindings: MicroPython on an RP2040 has SHA-256 but no curve arithmetic.

| Binding | Framing | Authentication |
|---|---|---|
| `serial` (USB CDC): Picos | One line per frame: the counter in decimal, a tab, the tag as 32 hex characters, a tab, the JSON, a line feed. The node accepts lines up to its `rx` (512 bytes, *scripted*) | The tag below |
| `tcp`: Pico W, ESP32, Pi, Jetson | The same lines on a TCP stream, found by DNS-SD `_neuromast._tcp` | The same tags: integrity, not secrecy. Linux nodes SHOULD add TLS 1.3 |
| `stdio`: services and adapters on the gateway host | One JSON-RPC object per line on stdin and stdout, or a Unix socket | The operating-system account and a peer check: the child process, or the socket's peer credentials (DC-29) |
| `mqtt` (MQTT 5): sites with a broker | The same lines as payloads on `nm/05/{thing}/down` and `/up` | The same tags. Commands MUST NOT be retained. A broker acknowledgement or Will is a hint, never an effect |

`tcp` and `mqtt` carry the same lines, so the serial vectors apply; cases of their own (a split line, a retained message) have no vectors yet.

**Keys.** All derivations are HKDF-SHA-256 (RFC 5869) with a 32-byte output unless stated. Pairing leaves a 32-byte secret `S` on the node and in the authority service.

- Link key: from `S`, salt 32 zero bytes, info `nm05 link`.
- Authority key: from `S`, salt 32 zero bytes, info `nm05 auth`.
- Instance id: from `S`, salt 32 zero bytes, info `nm05 id`, 8 bytes.
- Session keys: from the link key, salt the 16 bytes of `ng` then the 16 bytes of `nd`, info `nm05 g2d` (gateway to node) or `nm05 d2g`.

`ng` and `nd` are 16 random bytes each, sent as 32 hex characters and decoded before use. Hex is lower case.

**The frame tag** is the first 16 bytes of HMAC-SHA-256 over the counter in ASCII decimal, one line feed, and the exact JSON bytes of the line. `hello` and its result use the link key at counter 0. Every later frame uses its direction's session key, with counters that start at 1 and only rise. An untagged line has counter `0` and the single character `-` as its tag. Only two are ever answered: `describe` with empty params, as a probe, and `pair`. Every other untagged line is dropped, a request for manifest parts included.

**DC-23.** A `hello` MUST NOT replace the current session or void an admission until the node has received one valid frame under the new session keys. Until then it is pending and the old one runs on.

## 5. Capability vocabulary

Nine capability **types** do what device classes do for USB: a new device needs no code of its own in the gateway or the agent. They are data, in `registry/capabilities.json`.

| Type | Meaning |
|---|---|
| `measure` | A number with a unit |
| `state` | A boolean or one of a closed list |
| `detect` | A model's claim about fixed regions: class, count, score and coverage. Always `inferred` |
| `capture` | A frame, clip or trace, read as a handle and released only as evidence |
| `switch` | A two-state output, held under a lease |
| `level` | A bounded integer output or setpoint, held under a lease. Its one argument is `level_<unit>` (`level_pct`, `level_mv`), and `nm:safe` gives the safe value |
| `pulse` | A self-ending output: on for a stated time, then safe. The preferred way to act |
| `run` | A native job with `args.op` of `start`, `pause`, `resume` or `cancel`, progress and a result reference (section 8) |
| `show` | One of a fixed list of messages, or a light, for the person in the room |

`measure`, `state`, `detect` and `capture` are properties, read with `read`. `switch`, `level`, `pulse`, `run` and `show` are actions: outputs, written with `write`, each with a sheet, a safe state and a stop domain.

**Quantity names** come from the registry, added to by pull request: eleven to start, among them `temperature` (`Cel`) and `soil_raw` (an ADC count with no unit). The gateway computes a calibrated fact from a raw count and keeps both.

**Why these standards.** WoT Thing Description 1.1 (https://www.w3.org/TR/wot-thing-description11/) has properties, actions, units and ranges; SenML (https://www.rfc-editor.org/rfc/rfc8428) fits a Pico; LADS, SiLA 2 and ROS actions shape `run`. Identity, emotion and person tracking have no type.

## 6. Description

A node carries a **manifest** (`schemas/manifest.schema.json`): the maker's facts in WoT vocabulary (`properties`, `actions`, `type`, `unit`, `minimum`, `maximum`, `readOnly`) plus the `nm:` terms below. On installation the gateway expands it, by fixed rules, into an **installed Thing Description** (`schemas/installed-description.schema.json`). It adds `@context`, the instance `id`, `base`, the security members, one form per capability, a top-level `nm:site` for the installation and an `nm:site` in each capability for the installer's facts. It changes none of the maker's capability members; the top-level `title` is the installer's. Credentials appear in neither.

| Term | Reason |
|---|---|
| **Set by the maker** | |
| `nm:type` | Generic handling (section 5) |
| `nm:kind` | `measured`, `computed` or `inferred` |
| `nm:fresh` | Report period and maximum usable age, kept apart |
| `nm:limits` | The sheet the enforcer holds: maxima, on-time, `max_hold_ms`, duty, budgets, `apply_ms`, and always `max_window_ms` (the longest admission or lease) and `settle_ms` |
| `nm:interlocks` | Interlocks the enforcer reads itself, by their names in `health`. `closed` allows an effect; `open` or `unknown` refuses it and ends a hold (DC-9) |
| `nm:safe` | The safe state a stop reaches: a token, or the readings that show it |
| `nm:done` | How completion is known: `self_ending`, `read_back:<ref>`, `native` or `none` |
| `nm:stop` | The output's stop domain |
| `nm:couples` | Inputs this output can change, for blanking |
| `nm:correlate` | On `run`. Whether a lost start can be found again: `client_ref`, `job_name` or `none` |
| `nm:admit` | On adapters. Who stops a late effect (DC-16) |
| `nm:detect`, `nm:capture`, `nm:show` | A detector's regions, classes, `min_cov` and model digest; a capture's media type, size and lifetime; a display's fixed messages |
| **Set by the installer, in a capability's `nm:site`** | |
| `class` | Benign, damaging or injurious, for this load in this place |
| `direction` | Per operation: `towards`, `away`, `unknown`, or `towards_if` with the readings it depends on. The key is the type's verb (`pulse`, `show`), a `switch` value (`on`, `off`), `up` or `down` for a `level`, or a `run`'s `op` |
| `enforcer` | `device`, `guard:<id>`, `instrument`, `adapter` or `gateway` |
| `budget_key` | Names the physical output, so two aliases spend one budget |
| `on_loss` | The state reached and the deadline once authority is lost (DC-14) |
| `stop` | The local stop, its domain and the date it was last tested |
| `prereq` | Manual prerequisites, and conditions the gateway checks before dispatch |
| `qual` | Each instrument operation's qualification record (`schemas/qualification.schema.json`); an unlisted one is refused as `unavailable` (SP-27) |
| `subject`, `cal`, `camera` | On inputs. What the reading is about, and its calibration, which a new probe voids. On `detect` and `capture`: purpose, mask, retention and an indicator that cannot be turned off |
| **Set by the gateway, in the top-level `nm:site`** | |
| `installation`, `binding`, `sec`, `manifest`, `fw`, `locator` | The installation, its binding, the link's protection (`wired`, `mac`, `tls+mac` or `os`), the digests installed, and where the unit was found |
| `attest`, `signer` | Identity strength and who vouches (section 7) |

An output with no sheet, safe state, completion rule or stop domain fails the manifest schema; an installed output with no class, direction, enforcer, budget key, loss bound or stop fails the installed schema. Other `nm:` terms are refused.

**DC-17.** Changing the attached load MUST void that capability's `nm:site`, even if the maker's manifest is unchanged.

**The Thing Description.** `@context` is the W3C TD 1.1 context followed by Neuromast's own, `https://neuromast.example/ns/v0.5/context.jsonld`, shipped as `schemas/context-v0.5.jsonld`. It maps the `nm` prefix and types `nm:site` and every other structured `nm:` term as `@json`, so a JSON-LD processor keeps arrays and nested objects as written. Lists of names (`nm:interlocks`, `nm:couples`) are sets of strings, because a JSON literal that is itself an array does not survive compaction.

**Forms.** `base` uses the scheme `nm+serial`, `nm+tcp`, `nm+stdio` or `nm+mqtt`: Neuromast's own, not registered WoT bindings. A form's `href` is the `ref`. `readproperty` is `read`; `observeproperty` is the `report` stream; `invokeaction` is `challenge` then `write`, with the action's input as `args`.

**The compute block** (Linux workers: `compute` in `health`, `nm:compute` in the manifest and description) has fixed fields, so a model is never offered to a board that cannot run it: `board`, `os`, `runtimes` (name to exact version), `ram_free_mb`, `storage_free_mb`, `thermal_c` and `camera_modes[]`.

## 7. Discovery, pairing and identity

**Discovery** produces candidates and grants nothing: USB enumeration, DNS-SD, a retained MQTT `describe`, or a typed address. The **probe** is `describe` on an untagged line. An unpaired node answers with `model`, `fw`, `manifest`, `paired: false` and `window_ms`, the time left in its pairing window (0 when shut). A paired node answers with `model`, `fw`, `paired: true` and `thing`, and nothing else.

**Pairing** needs one physical act and is defined on `serial` only.

1. The person presses the node's button. The node inhibits its outputs and opens a 60-second window (*scripted*).
2. The console shows the candidate's model, firmware digest, capabilities and wiring sheet. On approval the authority service draws a fresh 32-byte `S`, derives the thing id, and sends `pair` with `v`, `thing` and `s` on an untagged line.
3. The node stores `S`, derives its keys and answers on an untagged line with `thing` and `proof`. The proof is the first 16 bytes of HMAC-SHA-256 under the **link key** over five lines joined by line feeds: `nm05 pair`, the thing id, `model`, `fw` and `manifest`, as the probe gave them. The node shuts the window; outputs stay inhibited until a session is confirmed.
4. The authority service checks the proof, which shows the node holds `S` and is the model and firmware approved, and hands the link key to the driver host.

- **DC-18.** No node ships with a default credential. `pair` MUST be refused outside the window, as `denied` with `field: window`, and by a paired node until it is wiped. A node accepts one `pair` per window.
- **DC-27.** During pairing the authority service MUST hold the serial port itself, exclusively. `S` MUST NOT pass through the driver host, a queue or a log.

`S` crosses the cable in clear: whoever holds the cable in the window can pair. Wireless-only nodes need a password-authenticated exchange, in a later binding.

**Three identities.** *Product:* the model and firmware digest. *Instance:* `urn:nm:thing:` and 16 hex characters, derived from `S` for a paired node (section 4) and drawn at random by the authority service for a `stdio` node; a serial number, port or address is only a locator. *Installation:* the gateway's binding of an instance to a site, subject, wiring sheet, calibration and physical outputs.

**Reconnecting, wiping and re-pairing.** A confirmed `hello` on any port restores reads under the same installation; admissions never carry over. A deliberate local hold erases `S`, the command table and any open holds and admissions; the wipe itself clears neither the stop latches nor what has been spent in the current boot. The wipe clock starts when the firmware starts, after its startup window, not at power-on. On the Pico the hold must begin at power-on and last at least the startup window plus the wipe hold (3 s + 10 s = 13 s, *scripted*; 15 s recommended, since boot overhead has no measured upper bound). On the ESP32 a press already down at startup is ignored: press again after the startup window and hold for the wipe hold (10 s, *scripted*), then release; on a paired node with an actuator, the press counts only with the stop contact closed and the wipe happens only while the actuation latch is set. Either way, the owner confirms success by seeing the node answer the probe as unpaired. The node returns as an unpaired candidate. Pairing again draws a new `S` and so a new instance id; the owner moves the installation at the console.

**Honest identity.** `attest` is `none` (imported or unpaired), `vouched` (a shared secret: the gateway could forge these readings), `signed` (a key only the node holds) or `attested` (a maker's certificate chain). A bare Pico is `vouched`.

## 8. Three driver kinds

1. **Microcontroller firmware.** A MicroPython library plus a capability table; C and Rust follow against the same vectors. The library owns framing, tags, the check order, the command table, the sheet, admissions, leases and the stop input.
2. **Linux services** (Pi, Jetson). Any executable speaking `stdio` or `tcp`. A camera worker offers `detect` and `capture` and has no output.
3. **Instrument adapters.** A process beside the gateway translating a documented vendor interface.

**Starting a service or adapter.** The launcher (the driver host, or the authority service under DC-29) runs the package's `entry` command with `--config <file>` appended, and talks to it on stdin and stdout. The file is JSON (`schemas/driver-config.schema.json`): the instance id, who launched it, a value for each `config` key and, for an instrument, the operations qualified here. A `secret` key holds no value: the launcher opens the secret from its keystore and passes it on an inherited, read-once file descriptor, whose number the file gives. Nothing secret is in the file, the arguments or the environment. The first exchange is `hello` without nonces. There is no `pair` on `stdio`: the owner's approval at the console is the installation.

**DC-19.** An adapter MUST expose only an allow-list of documented operations, MUST keep native identifiers and errors, and MUST NOT bypass an interlock, send an undocumented command or change firmware.

**Native runs.** A `run` capability takes `args.op`.

- `start` begins a run. Where `nm:correlate` is `client_ref`, the adapter passes `cmd` as the instrument's client reference.
- `pause`, `resume` and `cancel` are each a new command with its own `cmd`, admission and receipt. Each names its run by exactly one of `of` (the `cmd` of a start this gateway made) or `job` (the native identifier from status, for a run started at the instrument).
- `accepted` means the native interface acknowledged the request. `completed` comes only from the instrument's own later status, with `basis: native`. A read-back in the event shows what the operation left, and a finished run's `result` gives its native reference and, where the adapter can serve the bytes, a `handle` (section 2.2).
- **A lost reply.** The gateway reads by `cmd`, and with `client_ref` the adapter looks the reference up. An empty lookup inside the maker's `correlate_wait_ms` answers `unknown` with `settling_ms`. After that, a missing reference is `failed` only where the vendor documents its record as complete.
- **The fence.** While a start or resume is `unknown`, the gateway refuses further starts on that output as `fenced`, with `retry: after_reconcile`. The fence is journalled, so it survives restarts. `stop` and operations qualified as towards safe are never fenced.

**Which operation a run accepts** (step 11 of section 3.1). With no run, only `start` is accepted, and the rest are refused as `prereq`. While a run is running, `pause` and `cancel` are accepted, `start` is `busy` and `resume` is `prereq`. While it is paused, `resume` and `cancel` are accepted, `start` is `busy` and `pause` is `prereq`. An operation also has to be qualified here (`unavailable` if not), and has to name the run that is there (`prereq`). `start` carries `program` and names no run; the others carry no `program`.

**DC-31.** An adapter MUST keep each started `cmd` with its native run identifier in storage that survives a restart, apart from the command table, until the instrument reports the run finished and its result handle has expired, or the owner reconciles it. `pause`, `resume` and `cancel` by `of` MUST resolve from that record after a restart or an eviction.

**DC-20.** Reconciliation happens at the console, as two separate decisions. *Release:* the owner lifts the fence after fresh native status shows the equipment in a known state. *Settlement:* a native record is attributed to the command only on evidence unique to it: its client reference, or being the only start by anyone inside the dispatch interval in the instrument's own job list. If another operator ran the same program in that interval, the outcome stays `unknown` for good, no result is attributed, and the reservation counts as spent.

The fixture `nm-sim-p1s` scripts the lifecycle a printer adapter has to show first. Its native names and its not-after deadline are the simulator's; the specification (section 7.7) says what follows if the Bambu P1S has none.

## 9. Packaging and the catalogue

A **driver package** is a folder with `driver.json` (`schemas/driver.schema.json`) and its artifacts: a UF2 image for firmware, a wheel or OCI image for services and adapters. *Scripted:*

<!-- schema: driver.schema.json -->
```json
{
 "name":"nm-sim-p1s",
 "version":"0.1.0",
 "kind":"instrument-adapter",
 "manifests":["sha256:b1a8ebc36c1c0ef1f189065a2e526ca7bab10e1730b2b1d371f1c1d25f4a8bb2"],
 "bindings":["stdio/nm05"],
 "targets":[{"os":"linux|macos","runtime":"python>=3.11"}],
 "artifacts":[{"file":"nm_sim_p1s-0.1.0-py3-none-any.whl","digest":"sha256:8dce59ee4f95ad0ce1b1556ef73cf466136ad48236cccedbe0e2a8b10cb4ddc3"}],
 "entry":["python","-m","nm_sim_p1s"],
 "config":{"address":{"type":"string","about":"LAN address"},"access_code":{"type":"secret","about":"LAN access code"}},
 "permissions":["network:lan"],
 "licence":"Apache-2.0",
 "maintainer":"neuromast-fixtures",
 "security_contact":"security@neuromast.example",
 "support_end":"2028-12-31",
 "reviewed_by":"none",
 "fixtures":["status","pause-hot","resume-lost-reply","cancel","unqualified-start"],
 "evidence":[{"suite":"nm-check 0.5","mode":"simulated","report":"sha256:217e88dea73f19ebf8b14c5cdd97cd9afe4767d405f831ba1f0aa87293528685"}],
 "status":"active"
}
```

`entry` and `config` are required for services and adapters. `reviewed_by: none` marks a driver nobody has read, including one a model wrote. `evidence[].mode` is `simulated`, `bench-measured`, `witnessed` or `reproduced`.

The **catalogue** is a free public git index of entries, per device and firmware, signed and versioned following The Update Framework (https://theupdateframework.io/). A withdrawn entry stays listed with its reason. A signature names a publisher and grants nothing on any site. Models have their own entries (`schemas/model-catalogue-entry.schema.json`).

**DC-21.** With a stale index, installed drivers keep reading. Installing or enabling a write-capable driver MUST need a fresh index or an owner override recorded at the console.

## 10. A new device in under an hour

The target: a first-time author, a documented USB thermometer with a working vendor library, a clean machine, and a `stdio` service as the driver. The clock runs from before installation to the first correctly attributed reading in an agent. Times are untried *targets*.

1. Scaffold: `neuromast new driver --type measure` writes `driver.json`, a manifest, a fake and a test file (10 minutes).
2. Fill the capability table and one read function; map the native error and the unplugged case to `unknown[]` (20).
3. Record a good and an unplugged sample, and run `neuromast check --sim` against the fake (10).
4. Install the real unit: the owner approves it at the console and enters the `config` values. `neuromast check --device` reruns the read groups (10).
5. Read it from a tools-only host, and open a catalogue pull request with `neuromast publish` (10).

The test of this hour and its pass criterion are in the specification, section 10; it has not been run. Pico firmware, and a write, are separate and longer clocks.

## 11. Conformance test list

The kit is free and two-sided: a simulated gateway tests a driver, and simulated devices (`nm-sim`) test a gateway. `registry/rules.json` lists every rule with its group and every group with its cases. A run MUST account for each rule as passed, failed or skipped with a reason.

| Group | Covers |
|---|---|
| **D** description | Both schemas, type placement, held-output limits and the loss bound (DC-14), direction keys, maker's members unchanged, the W3C TD schema, a JSON-LD round trip |
| **R** read | Strict SenML, gaps, a reading the node cannot make (DC-25) |
| **A** authentication | Frames a node drops; untagged lines (DC-3); a slow line (DC-12); a replayed `hello` (DC-23) |
| **W** write | Bounds, budgets, `busy`, dry runs, retries and conflicts, the check order (DC-22), a crash and a lost reply (DC-26), eviction, a period boundary, a tick wrap |
| **K** admission | Nonces, deadlines, forged arguments, the challenge proof (DC-30), the refusal proof (DC-26), handover and its race (DC-24) |
| **S** stop | From every state; latches across reconnect and reboot (DC-28) |
| **L** lease and loss | Holds on `switch` and `level`; renewals refused by label, budget and `max_hold_ms`; replacement and continuous on-time; an interlock; expiry; a lost tally |
| **P** pairing | The window, the proof, a refused `pair`, wipe and re-pairing |
| **I** instrument | The run lifecycle, a lost reply, the fence, an unqualified operation, the run table and a restart (DC-31), a late request (DC-16), the launcher's accounts (DC-29) |
| **C** camera | Claims under `min_cov`, a capture by handle, a covered lens |
| **X** cross-record | What no single schema sees: a rule against its grant, an approval against its digest, a transcript against its `qual` |
| **N**, **V** controls | Cases that have to succeed; faulty drivers the kit has to catch |

**On hardware** the same groups rerun with `--device`; output cases only with `--allow-actuation`, on a benign fixture, when the owner asks in that session.

## 12. Worked example

All values are *scripted*. The fixture device, `nm-sim-plant@1.0.0`, has a soil probe, a pulsed lamp, a `show` (`oled`), a held light (`glow`) and a `dimmer` behind a `cover` interlock. The last two exist to exercise leases, `level` and interlocks; the owner's PicoBricks node omits them. `vectors/fixtures/` holds each fixture's manifest and installed description (this node, a printer adapter, a spectrometer adapter and a tray camera worker); `fixtures/records/` holds the qualification records.

<!-- schema: installed-description.schema.json -->
```json
{
 "@context":["https://www.w3.org/2022/wot/td/v1.1","https://neuromast.example/ns/v0.5/context.jsonld"],
 "id":"urn:nm:thing:31b611ee33e02a2d",
 "title":"Basil probe and attention lamp",
 "version":{
  "model":"nm-sim-plant@1.0.0",
  "instance":"1"
 },
 "base":"nm+serial://basil-1/",
 "securityDefinitions":{
  "paired":{"scheme":"psk"}
 },
 "security":["paired"],
 "nm:site":{
  "installation":"basil-1",
  "binding":"serial/nm05",
  "sec":"wired",
  "attest":"vouched",
  "signer":"gateway:bench-mac",
  "manifest":"sha256:dd89022e516378c61a936f856915010dbf0d821f12769f35d9f394587cd5b3cc",
  "fw":"sha256:7398de3cdeef9b66c21260389a74ea3f78f0329e42d84d57b95078cad6846f0d"
 },
 "properties":{
  "soil_raw":{"type":"integer","minimum":0,"maximum":65535,"readOnly":true,"observable":true,"nm:type":"measure","nm:kind":"measured","nm:fresh":{"period_s":60,"max_age_s":180},"forms":[{"href":"soil_raw","op":["readproperty","observeproperty"]}],"nm:site":{"subject":"basil","cal":"none"}},
  "button":{"type":"boolean","readOnly":true,"observable":true,"nm:type":"state","nm:kind":"measured","nm:fresh":{"period_s":1,"max_age_s":2},"forms":[{"href":"button","op":["readproperty","observeproperty"]}],"nm:site":{"subject":"basil"}},
  "cover":{"type":"string","enum":["closed","open"],"readOnly":true,"observable":true,"nm:type":"state","nm:kind":"measured","nm:fresh":{"period_s":1,"max_age_s":2},"forms":[{"href":"cover","op":["readproperty","observeproperty"]}],"nm:site":{"subject":"bench"}}
 },
 "actions":{
  "lamp":{"input":{"type":"object","required":["for_ms"],"properties":{"for_ms":{"type":"integer","unit":"ms","minimum":1,"maximum":500}}},"nm:type":"pulse","nm:safe":"off","nm:done":"self_ending","nm:stop":"lamp","nm:limits":{"max_on_ms":500,"on_ms_per_min":1000,"max_window_ms":600,"settle_ms":0},"forms":[{"href":"lamp","op":"invokeaction"}],"nm:site":{"class":"benign","direction":{"pulse":"away"},"enforcer":"device","budget_key":"31b611ee33e02a2d/lamp","on_loss":{"to":"off","within_ms":600},"stop":{"local":"series latching switch","domain":"lamp","tested":"2026-11-22"},"prereq":["stop_tested"]}},
  "glow":{"input":{"type":"object","required":["on"],"properties":{"on":{"type":"boolean"}}},"nm:type":"switch","nm:safe":"off","nm:done":"none","nm:stop":"glow","nm:limits":{"max_hold_ms":3000,"on_ms_per_min":2600,"max_window_ms":2000,"settle_ms":0},"forms":[{"href":"glow","op":"invokeaction"}],"nm:site":{"class":"benign","direction":{"on":"away","off":"towards"},"enforcer":"device","budget_key":"31b611ee33e02a2d/glow","on_loss":{"to":"off","within_ms":5000},"stop":{"local":"series latching switch","domain":"glow","tested":"2026-11-22"},"prereq":["stop_tested"]}},
  "oled":{"input":{"type":"object","required":["msg","for_ms"],"properties":{"msg":{"enum":["ok","water_me","probe_out"]},"for_ms":{"type":"integer","unit":"ms","minimum":1,"maximum":10000}}},"nm:type":"show","nm:safe":"blank","nm:done":"self_ending","nm:stop":"oled","nm:show":{"messages":["ok","water_me","probe_out"]},"nm:limits":{"max_on_ms":10000,"max_window_ms":11000,"settle_ms":0},"forms":[{"href":"oled","op":"invokeaction"}],"nm:site":{"class":"benign","direction":{"show":"away"},"enforcer":"device","budget_key":"31b611ee33e02a2d/oled","on_loss":{"to":"blank","within_ms":11000},"stop":{"local":"display power switch","domain":"oled","tested":"2026-11-22"}}},
  "dimmer":{"input":{"type":"object","required":["level_pct"],"properties":{"level_pct":{"type":"integer","unit":"%","minimum":0,"maximum":80}}},"nm:type":"level","nm:safe":{"level_pct":0},"nm:done":"none","nm:stop":"dimmer","nm:interlocks":["cover"],"nm:limits":{"max_hold_ms":3000,"on_ms_per_min":4000,"max_window_ms":2000,"settle_ms":0},"forms":[{"href":"dimmer","op":"invokeaction"}],"nm:site":{"class":"benign","direction":{"up":"away","down":"towards"},"enforcer":"device","budget_key":"31b611ee33e02a2d/dimmer","on_loss":{"to":{"level_pct":0},"within_ms":2000},"stop":{"local":"series latching switch","domain":"dimmer","tested":"2026-11-22"},"prereq":["stop_tested"]}}
 }
}
```

**The wire.** `vectors/serial-nm05.jsonl` holds 243 lines as real bytes with real tabs, each with its key, the node's clock, a note and what a node does with it: `accept` or `drop` (`no_reply` marks a lost reply on `stdio`). `keys-nm05.json` gives the public test secret `S` (bytes `00` to `1f`) and every derived key in full; `tags-nm05.jsonl` gives each authority-tag input, and `authority-nm05.jsonl` gives 13 cases for the authority service: what it may conclude from a refusal, a newer challenge and an exchange's timing. A few lines are printed here: `>` is gateway to node, `<` node to gateway, `⇥` the tab. Each line carries its `group`: `pair`, `session`, `drops`, `write`, `crash`, `recovery`, `unknown`, `hold`, `replace`, `preview`, `boundary`, `wrap`, `level`, `interlock`, `evict`, `handover`, `stop`, `reboot` or `wipe`.

*An admission with its proof, a write, its completion and an exact retry:*

```text
> 6⇥5bf8caca22e1235355f75b9fefc4ae6e⇥{"jsonrpc":"2.0","id":9,"method":"challenge","params":{"ref":"lamp","cmd":"c8","ttl_ms":600,"an":"a100000000000001"}}
< 5⇥f9545e96f317fd4eb941895b2d1ac5f4⇥{"jsonrpc":"2.0","id":9,"result":{"nonce":"051e4a6d8e60e6fd","boot":"b7","rev":1,"now":120350,"end":120950,"proof":"8f0fb00f54af0900c60e95a814014507"}}
> 7⇥9bf429904ced41d4ec74f937c4d13692⇥{"jsonrpc":"2.0","id":10,"method":"write","params":{"ref":"lamp","args":{"for_ms":400},"cmd":"c8","rev":1,"adm":{"nonce":"051e4a6d8e60e6fd","end":120950},"auth":"4274ae97a1093207d1256a3506e68570"}}
< 6⇥f329211a179bf264310ffc54bfb4e083⇥{"jsonrpc":"2.0","id":10,"result":{"cmd":"c8","state":"running","rev":2,"until":120765}}
< 7⇥ba2eb498aa4353420aaaa4816234e32c⇥{"jsonrpc":"2.0","method":"event","params":{"kind":"command","cmd":"c8","state":"completed","basis":"reported","tick":120766,"left":{"on_ms_per_min":600}}}
> 8⇥1fe727cd601f02be16140c98fb410f24⇥{"jsonrpc":"2.0","id":11,"method":"write","params":{"ref":"lamp","args":{"for_ms":400},"cmd":"c8","rev":1,"adm":{"nonce":"051e4a6d8e60e6fd","end":120950},"auth":"4274ae97a1093207d1256a3506e68570"}}
< 8⇥7a17eb3093217042204e4b1b55bc525f⇥{"jsonrpc":"2.0","id":11,"result":{"cmd":"c8","state":"completed","rev":2,"until":120765,"basis":"reported","dup":true}}
```

The tag for `c8` covers `nm05 auth`, the thing id, `b7`, the nonce, `120950`, `c8`, `lamp`, `1` and `for_ms=i:400`. The completion is the controller's word: nothing proves the lamp lit.

*A hold with 200 ms left in its budget. A validly signed renewal for 300 ms more is refused, and the node ends the hold on its own clock:*

```text
> 11⇥fe868dce21f1264a21899c08ae5d4e2c⇥{"jsonrpc":"2.0","id":43,"method":"challenge","params":{"ref":"glow","cmd":"h1","ttl_ms":700,"an":"a10000000000000b"}}
< 12⇥ae6d77cc8abe6f2bf7e6bf380ef421f7⇥{"jsonrpc":"2.0","id":43,"result":{"nonce":"295eacbd24ff5d48","boot":"b7","rev":7,"now":202100,"end":202800,"proof":"e09aeee5b1b56281ef93e36d9e110d4c"}}
> 12⇥eec69a6bb2e145d27316c3c933ccaae1⇥{"jsonrpc":"2.0","id":44,"method":"renew","params":{"ref":"glow","cmd":"h1","rev":7,"adm":{"nonce":"295eacbd24ff5d48","end":202800},"auth":"0233e1ec32697b2f06feba4cea595b7c"}}
< 13⇥e3839f56d4eb578aa2cc525f32b939ef⇥{"jsonrpc":"2.0","id":44,"error":{"code":-32000,"message":"refused","data":{"reason":"over_budget","field":"on_ms_per_min","value":300,"unit":"ms","bound":200,"retry":"later","retry_after_ms":37850,"enforcer":"device"}}}
< 14⇥dfae4165b5b332a6b3d6614f128e1d01⇥{"jsonrpc":"2.0","method":"event","params":{"kind":"lease","cmd":"h1","state":"cancelled","why":"lease_expired","basis":"reported","tick":202500,"rev":8}}
```

**Instruments and cameras** (`vectors/stdio-instrument.jsonl`, 93 messages). The simulated printer is paused with the hot end still at 220, which is why `towards_if` counts `pause` as towards safe only below 50; resumed through a lost reply that a second lookup finds by client reference; and cancelled by `job`. A message can pass the schema and still not be permitted on an installation:

```text
> {"jsonrpc":"2.0","id":112,"method":"write","params":{"ref":"print","args":{"op":"start","program":"benchy"},"cmd":"k5","rev":7,"dry":true}}
< {"jsonrpc":"2.0","id":112,"error":{"code":-32000,"message":"refused","data":{"reason":"unavailable","field":"op","value":"start","enforcer":"adapter","retry":"after_owner","dry":true}}}
```

The simulated spectrometer takes no client reference. A start whose reply is lost stays `unknown` for good, because another operator ran the same program in the same interval (DC-20). After the owner releases the fence, a result is fetched by handle and a run is cancelled by `of`. A start held too long in the controller's queue is refused by the controller; a second start is `busy`; and after the adapter restarts, the run is still cancelled by `of`. The simulated tray camera reads four pockets, one hidden by a hand:

```text
> {"jsonrpc":"2.0","id":137,"method":"read","params":{"refs":["tray","lens"]}}
< {"jsonrpc":"2.0","id":137,"result":{"boot":"t1","seq":4,"tick":20000,"pack":[{"n":"lens","vs":"clear"}],"claims":[{"n":"tray","frame":19950,"model":"sha256:7fb593880e26a8bdac6e6adc686b0dc07c85aeee65a75c824d6cc2a2b0982ab0","items":[{"region":"p1","cls":"occupied","count":1,"score":0.97,"cov":1.0},{"region":"p2","cls":"empty","score":0.93,"cov":1.0},{"region":"p3","cov":0.35,"why":"occluded"},{"region":"p4","cls":"occupied","count":1,"score":0.88,"cov":0.92}]}]}}
```

## 13. Sources and checks

Standards are cited where they are used. Record digests use JCS (RFC 8785); licences are SPDX identifiers.

[Schemas](schemas/) · [Reference vectors](vectors/) · [Rule registry](registry/)
