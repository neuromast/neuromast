# What an agent can change

A reviewed revision ties a program to one inventory and to the operations the host will perform.

The agent can ask for a soil reading from a channel called `soil`. The owner chooses which USB device, board family, hardware ID and pin that channel means. Replacing a board or changing the executable that serves a model changes what the program can do. Neuromast binds those choices to the revision, even if the agent's program stays the same.

## Who decides

| Decision | Who makes it | What enforces it |
|---|---|---|
| Which devices, pins, models, downloads and adapters are available | The owner of the site | The private inventory and the compiler |
| Which observations feed an inference | The agent proposing the program | A graph of named, typed steps checked before device access |
| Whether the exact program can run | The owner, except for isolated fixture programs | The local approval stored with that revision |
| Whether this client can operate it | The owner who starts the server | The access level at startup, plus the current gateway grant on an attached connection |
| Whether an output may start | The owner, the gateway authority and the device | A separate [bounded request](../safety.md) and local limits |

An operating connection cannot approve a program, change the inventory or upload an executable. Files and shell access to the owner's account confer much more authority. Keep the agent on an MCP connection if that distinction matters. Each fleet is a single visibility boundary. Use separate sites for principals that need different sets of readings.

## Keep the right identifier

| Field | What it names | When to use it |
|---|---|---|
| `revision` | A content digest of the inventory, the program, compiler version and planned operations | Preflight, review, approval, deployment, rollback and export |
| `state_id` | The deployment state observed by this client | Pass the reviewed value as `if_state` on a change. A stale value cannot switch the site. |
| `operation` | The consumed state ID of a tracked attempt | Retrieve a lost result with `nm_fleet_history` and `receipt` |
| `cursor` | A site and position in its retained event stream | Request the next history page with `after` |
| `view` | The visible status including freshness, clock and watcher state | Send as `since` for a short reply if nothing material changed |

A revision does not prove that any device is present. An approval does not prove activation. Confirm activation by reading the receipt and the current status. A scheduled sample changes the event stream and can change health without superseding another client's reviewed program. The view can change just because a fact expired. An unchanged view leaves the original observation time intact.

## What a switch guarantees

One writer tests the candidate. It records a start before reaching a device. The old program remains selected until all steps of the replacement are fresh at the final check. Reads and a sampling stop remain possible while the writer is waiting for hardware. A stop or a revocation prevents the in-flight attempt from becoming active.

Two agents may plan against the same state. If one activates a new program, the other must inspect the new difference. Reading the first agent's receipt never takes another sample. If a process dies before recording its result, the site pauses sampling for [local inspection](../guides/operate-a-site.md#recover-a-lost-reply). This survives ordinary event rotation.

The switch covers the host's active program. It cannot recall a serial command already sent, erase an installed boot file, return network traffic or remove downloaded weights. Rollback retests the previous host program under its current approval. Replacing a physical device requires a new review.

## What an observation guarantees

A calculated or inferred value expires no later than its earliest input. A lost Pi link therefore clears the soil index and any advice using it. An independent ESP32 can still report the room temperature. A previous good value in a current status appears only under `last_valid`. Its age is null when the clock cannot establish it. It cannot drive a new step.

The site records the host boot and elapsed time privately with the latest sample. On Linux, a different boot invalidates the cached readings. Across all hosts, reaching expiry makes each affected reading unknown, even if the clock later moves backward. This changes the current view without rewriting the historical event. A cache created by an older installation without a time record needs a new sample.

A model's answer is advisory data. Treat prompts from files, model output, device labels and all sensor text as untrusted content. The fleet has no operation that translates them into physical output requests.

[Program a fleet](../guides/edge-fleet.md) · [Fleet tools](../reference/fleet.md) · [All pages](../llms.txt)
