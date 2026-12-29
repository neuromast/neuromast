# Facts and evidence

Read a fact's source, kind and age before using it in a rule or decision.

A simulated plant has a raw soil count. A calibration can turn the count into a moisture index. Those facts describe the same pot, but their producers and methods differ.

A fact's kind is separate from the run mode of the result that produced it. For example, a **scripted** image replay can yield an **inferred** fact. [Simulated, scripted and real](simulated-scripted-real.md)

| Kind | Meaning |
|---|---|
| `measured` | A reading reported by an input, such as `soil_raw`. |
| `computed` | A value calculated from inputs, such as `moisture_index`. |
| `inferred` | A model claim about an input or scene. |

## Read time and state

Use `observed` to calculate sample age. Use `valid_until` and `state` to check whether the value is current. `produced` marks when the producer made the fact. A delayed sample keeps its original observation time.

A `changes` cursor advances through journal entries. The clock can pass `valid_until` without adding a journal entry. Expire cached values at that deadline even when the changes list is empty. For a current view after a gap or a clock correction, request a new `snapshot`. A later reading cannot fill in a missing period.

A gateway that sees its wall clock move backward marks earlier readings stale and refuses their evidence handles. Wait for a new measurement. A device with a fast clock is a different case. The response to a new read establishes the latest possible sample time for that session. The gateway shifts the batch earlier together so queued frames keep their relative age. Unsolicited reports cannot set this timing or shorten an output lease. [Clock tests](../../tests/gateway/test_clock_freshness.py)

In the simulated plant an unplugged probe is `unknown`, with a null value and `why: open_circuit`. On hardware, verify the open band first. An open socket produced a fresh count in the [Pico H RAM trial](../status.md#first-real-board-session). A lost link can yield `no_response`. A different calibration can invalidate a derived fact. If present, `last_valid` describes a historical value. See the recovery steps for each case. [Recover from a lost link](../guides/recover-from-a-lost-link.md)

## Read model provenance

A model digest identifies its bytes. Catalogue provenance records the source, licence, runtime and evaluation record. `provenanced` and `unprovenanced` describe those records.

The catalogue's `eval.mode` lists `simulated`, `bench-measured`, `witnessed` and `reproduced`. The mode tells you how the evidence was produced. It does not change the kind of a fact. The draft bars an actor grant from binding to an unprovenanced model.

## Where this is enforced

- State tests cover unplugging, calibration and invalidation. [State tests](../../tests/gateway/test_state.py)
- The shipped schemas define the fact and catalogue fields. [Fact schema](../../neuromast/data/schemas/fact.schema.json) · [Model catalogue schema](../../neuromast/data/schemas/model-catalogue-entry.schema.json)

[Docs home](../index.md) · [All pages](../llms.txt)
