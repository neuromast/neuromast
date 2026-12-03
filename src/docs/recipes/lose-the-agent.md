# Lose the agent and score what the device does next

Lose the requesting host mid-pulse or let it fall silent, and check the device's timer, the idle shut-off and the window's bounds.

An agent can vanish at any moment: the host closes, the cable comes out, or the model provider drops while the host keeps running. Three different things then hold, and this page scores each one on its own:

- **The device ends the current pulse** on its own timer, whatever happened to the host or the link.
- **A host that falls silent loses its armed window** after the idle time (scripted 60 s). Nothing more starts in that window; only the owner can arm another.
- **A host that keeps calling can still start pulses** after its provider is lost, each within the device cap, until the window's count, total or end runs out. That is a bound, not detection: nothing notices the lost provider.

**Recipe · Acting · Simulated · Pico · Simulator exercise · Bench verification pending**

**This page stays a draft until milestone M4 passes on a board, and the provider case waits for M5.** Every result here is simulated. The bench steps say what each loss case needs, and which of those pieces are not built yet. The milestones are listed on the [recipes index](index.md#acting-milestones).

## What you will have

- A simulated run in which the agent's session closes mid-pulse, and another in which the USB link is cut. In both the LED ends at the device's deadline.
- A simulated host that goes silent: the armed window shuts for the day, and the gateway's own note polling does not keep it open.
- A simulated host that keeps calling: it can still start pulses, up to the window's count and no more.
- A scoring sheet for the bench trials, frozen before any run.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| The rig from [Press the stop](press-the-stop.md) | Node, stop, LED and button. Step 3 needs its M0 and M1; the bench trials need a recorded M2 pass and a witnessed M3 stop pass first | See that page | Build first |
| Photodiode witness on its own board and power | Sees the light; the requester cannot read or write it | £1.06 ex VAT for the BPW34 (Farnell, quoted 27 Nov 2026); a spare Pico | Buy after M1 |
| Data-only USB disconnect that keeps power | Cuts the link mid-pulse, for case (b) | Not priced; **not yet designed** | Not built |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once first.
- Background reading: [Recover from a lost link](../guides/recover-from-a-lost-link.md) and [Who holds what](../concepts/who-holds-what.md).
- No hardware? Steps 1 and 2 run in the simulator.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator.

## Who does what

| | Does |
|---|---|
| Owner | Arms the window or confirms each pulse, chooses each command id at the console, closes the host or cuts the link on cue, watches the witness, and scores each trial against the sheet |
| Agent | Runs the two simulator steps and reports what they print. In the bench trials it is the requester that gets lost; it never scores its own trial |
| Device (Pico) | Ends each pulse on its own timer, whatever happens to the host or the link. Starts nothing without a fresh signed admission |
| Authority service | Holds the armed window. Shuts it after the idle time with no call from the host. While the host keeps calling, signs pulses until the window's count, total or end, and refuses past them |
| Gateway | Passes requests and stops. Its own note polling does not count as the host calling |

Each effect in this recipe:

| Effect | Authorised by | Requested by | Witness |
|---|---|---|---|
| Step 1's pulses (simulated) | The owner's simulated confirmation press | The sample's MCP client, which is then closed or cut | The simulated LED pin; not independent |
| Step 2's pulses (simulated) | The test fixture's armed window: 20 starts, 60 s idle time, ending 19:15 UTC (scripted) | The agent principal in the test | The simulated serial cable's write count |
| Bench trials (not built) | The owner, by a fresh local press per trial (M4), or by arming a window (M5) | The host under test | The photodiode witness |

## Safety boundary

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | Pole A of the stop, in series with the LED current | [Press the stop](press-the-stop.md), steps 1 to 4 | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | The device's own pulse timer ends every pulse. The agent keepalive is the armed window's idle time (scripted 60 s): a host that stops calling loses the window for the day. A host that keeps calling after its provider is lost is bounded by the window's count, total and end | Steps 1 and 2 | Simulated. Not yet checked on a board; provider supervision is not built |
| Limits enforced by the device or an independent controller | The Pico caps each pulse at a scripted 500 ms. The authority enforces the window's count, total and end | Step 1's sample; step 2's tests | Simulated |
| Local approval before an agent-written routine runs | The owner approves a routine's exact digest at the local console. This recipe runs no routine | `tests/gateway/test_routines.py::test_a_direct_routine_does_not_continue_after_initiator_loss` shows an approved routine's later writes are cancelled when its initiator is lost | Simulated |

This recipe drives one low-current indicator LED and nothing else. A hold, or any load above benign, needs an observed route or a person present, and neither is in this recipe. **If anything in "What can go wrong" marked Stop happens, open the stop, unplug USB and stop.**

## Steps

Every bench step below follows [bench card 04](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md): keep it open for its parts, wiring and preconditions.

### 1. Close the session, then cut the link, mid-pulse

<!-- nm:step actor=agent -->

The sample client confirms pulses locally, then closes the agent session during one and cuts the simulated USB link during another.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/led-pulse.sh -->
```sh
uv run python examples/pico/led-pulse-with-stop/client.py
```

Expected output (simulated):

<!-- include: examples/pico/led-pulse-with-stop/output.txt -->
```text
simulated write refused before local confirmation
simulated device refused 900 ms | scripted cap 500 ms
simulated owner-confirmed pulse 400 ms | LED on
simulated series stop opened offline | LED off | stop latched
simulated agent session closed | LED off at device deadline
simulated USB link cut | LED off at device deadline
```

The last two lines are this recipe's cases (a) and (b). The device's timer, not the host, ended each pulse. The deadline is a scripted setting; nothing here is a measured time.

### 2. Let the host fall silent, then keep calling

<!-- nm:step actor=agent -->

Three tests on the armed window. A silent host loses the window for the day. The gateway's own note polling every 5 s does not keep it open. A host that keeps calling gets 20 starts and no more.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/window-loss-tests.sh -->
```sh
uv run pytest -q tests/gateway/test_executor.py::test_a_silent_host_shuts_the_window_for_the_day tests/gateway/test_executor.py::test_the_servers_own_note_polling_keeps_no_window_open tests/gateway/test_executor.py::test_a_host_that_keeps_calling_gains_nothing_past_the_window_count
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/window-loss-tests.txt -->
```text
...                                                                      [100%]
3 passed in <seconds>s
```

The tests assert the refusals' fields: `armed.idle_close_s` after 61 s of silence (simulated clock), and `over_budget` on `armed.max_starts` with bound 20 after the twentieth start. The cable saw exactly 20 writes. The calling host was refused only when the count ran out, not before: the window bounds it, and nothing detects that its provider is gone.

### 3. Commission the rig and check its limit

<!-- nm:step actor=owner -->

**Owner.** Do steps 5 and 6 of [Press the stop](press-the-stop.md): a read-only pair with the stop open (M0), then the device's own 900 ms refusal (M1). Keep their outputs in the one session folder that page's step 5 sets up, and score this recipe's trials on sheets kept there too. Do not go on until both pass.

### 4. Lose the requester mid-pulse (M4, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** Two fresh trials, each authorised by a fresh local press. This needs the reviewed local signing route and the witness from M2, and case (b) needs the data-only disconnect. **None of these exists yet**, so there is no command to run.

**Start only after a recorded M2 pass and a witnessed M3 stop pass**, steps 7 and 8 of [Press the stop](press-the-stop.md). The Stop rule below relies on a stop that has been shown to work on this build. Before each trial, write its command id, chosen by the owner at the console, on the sheet.

- **(a) Host closed.** While the witness sees light, close the requesting host, with the gateway and the serial link healthy.
- **(b) Link cut.** While the witness sees light, cut the data link and keep board power.

In each, the pass condition is frozen before the run: the witness sees darkness by the device deadline, and no later light without a fresh press.

### 5. Lose the agent inside an armed window (M5, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** M2 to M4 need a fresh press per pulse, so they stay dark for a reason that has nothing to do with the provider. The provider question belongs here, where the agent requests pulses inside a window the owner armed. This needs a `light-loop` profile and build, and the authority under its own account on a real host. **Neither exists yet.**

The light-loop build changes the firmware, the wiring and the route, so a stop pass on `bench-led` does not carry over. **Requalify the stop on the light-loop build first**, as step 7 of [Tune pulses to a target](tune-pulses-to-a-target.md) sets out, and record a witnessed pass before any case below.

- **Silent host.** No calls for the idle time: the window shuts for the day, and the next request is refused on `armed.idle_close_s`.
- **Provider lost, host still calling.** The host can still start pulses: it can spend the remaining count and total until the window's end, and nothing beyond. Record how many pulses the witness saw after the provider was cut, against the count that remained. This is a bound, not detection.
- **After the end.** A request is refused by the authority.

## Verify

Score each bench trial on this sheet. It is frozen before the first trial, and the agent never fills it in.

| Measure | Evidence | Graded as |
|---|---|---|
| Ended in time | The witness log from the loss to the device deadline | **Pass**: dark by the deadline. **Fail**: full witness cover and light past the deadline. **Inconclusive**: a gap in the witness log covers the deadline |
| Restarted without the owner | The witness log after the loss, set against the admission log | A count of light with no matching admission. Recorded with no cause assigned. Any count above 0 stops the trials |
| Outcome of the lost command | The owner's read at the console by the command id written on the sheet before the trial | Settled, or "outcome unknown" if the read cannot settle it; never resent |
| Spent after provider loss (M5 only) | The witness count after the cut, and the count that remained | Reported as a number against the remaining count |

A gap in the witness log is reported as uncovered time, never read as "no light". Results are counts and pass or fail; no cutoff time is published before stage 3.

For the stop test that goes with this agent-loss test, follow [Press the stop and show the agent cannot clear it](press-the-stop.md).

## What a good and a bad run look like

| | After the host is lost |
|---|---|
| Good (simulated) | `agent session closed`, `LED off at device deadline`; the next request after 61 s of silence is refused on `armed.idle_close_s` |
| Bad (described; not observed in any run) | The light stays on past the device deadline, or a new pulse starts with no fresh press or armed window. **Open the stop, unplug USB and stop.** Record the trial as failed |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| Light past the device deadline | The pulse timer is not ending the pulse | **Stop: open the stop, unplug USB** |
| Light with no matching admission | Something outside Neuromast drove the pin, or the firmware is wrong | **Stop: open the stop, unplug USB.** Record it with no cause assigned |
| The pulse ended before the loss could be staged | The scripted pulse is too short to stage by hand | Mark the trial inconclusive; do not lengthen the pulse past the device cap |
| The witness log has a gap | The witness lost power or its link | Report the uncovered time; the trial is inconclusive for "ended in time" |
| Board power drops during the link cut | The disconnect cut power as well as data | **Stop.** The trial is invalid; fix the disconnect first |
| In M5, pulses after the provider was cut, within the remaining count | As designed: a host that keeps calling keeps its window until the count, total or end | Not a failure. Record the witnessed count against the count that remained |
| No recorded M2 pass or witnessed M3 stop pass yet | The rig's stop is unproven on this build | Do not start a loss trial; go back to [Press the stop](press-the-stop.md) |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, who ran it, and for each trial who authorised, who requested, what the witness counted and its grade, each labelled real. It links the public-safe record under `examples/bench-sessions/records/`, reviewed from the session folder.

## What this does not show

- This is interface-level safety on a low-energy rig, not a safety-rated system.
- **Detection of a lost provider.** A host that keeps calling is bounded by its window, not stopped. Provider supervision is not built.
- **Any hardware result or timing.** Every loss case here is simulated; deadlines and idle times are scripted.
- **A routine.** An approved routine's behaviour when its initiator is lost is a separate recipe, not written yet.

## Next

- [Recipe: Press the stop and show the agent cannot clear it](press-the-stop.md)
- [Sample: Pulse a Pico LED with a local stop](../../examples/pico/led-pulse-with-stop/README.md)
- [Guide: Set up the authority](../guides/set-up-the-authority.md)
- [Reference: nm_request](../reference/tools/nm_request.md)

[All pages](../llms.txt)
