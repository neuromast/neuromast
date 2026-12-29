# Tune pulses to hit a target light reading inside an owner-armed window

Bring a light reading to a target with self-ending LED pulses inside a window the owner armed, scored by a separate witness.

An agent that tunes a real output needs room to try, and the owner needs a hard edge around that room. Here the owner approves a window at the console: a count of starts, a total on-time, an idle time and an end. The agent may only send pulses that end on the device's own timer, and a second sensor it cannot read decides how close it came.

**Recipe · Acting · Simulated · Pico · Simulator exercise · Bench verification pending**

**What runs today is the baseline, not the agent.** In the simulator a fixed, hand-written proportional controller stands in for the agent and sends every pulse. A model tuning against that baseline is not built yet, and neither is any bench step: the light-loop firmware profile and build, the reviewed signing route and the witness on its own power all belong to milestone M5. The page says so where each would go. The milestones are listed on the [recipes index](index.md#acting-milestones).

**Pulses only, never a level.** On a route that cannot prove a model turn, such as Claude Code over stdio, the draft specification allows an agent's direct request only for benign, self-ending effects inside a window the owner armed (`SP-24`). Holding the LED at a level, or anything above benign, needs an observed route or a person present (`SP-25`). So this recipe tunes the length of each pulse; it never holds the light on.

## What you will have

- A simulated run in which a baseline controller brings the witness reading from 60.6% below a target of 36,000 counts to 0.2% above it in 13 pulses (simulated).
- A simulated run of the window's edges: a refusal before the owner approves it, a refusal on its total with starts left, and a refusal after its end, each from the authority service.
- A simulated run in which the agent leaves mid-pulse and the LED goes dark at the device's own timer.
- A pass mark for an agent run against the baseline, and the owner's bench sequence for M5, both set down before either exists.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| The rig from [Press the stop](press-the-stop.md): Pico, two-pole stop, low-current LED, resistor and button | Node, local stop and benign load | See that page | Build first |
| Light sensor on GP26 (scripted), facing the LED inside the same enclosure | The device's own reading, which the agent tunes against | Part not chosen; not priced | Not chosen |
| Photodiode (Vishay BPW34) and a spare Pico on its own power | The witness: a second sensor facing the same LED, with no wire to the node and no route to the agent | £1.06 ex VAT for the BPW34 (Farnell 1045425, quoted 27 Nov 2026); the Pico is a spare | Buy after M1 |
| Multimeter and USB data cable | Bench checks | Not priced | Check |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once first.
- Background reading: [Set up the authority](../guides/set-up-the-authority.md), [Who holds what](../concepts/who-holds-what.md) and [Simulated, scripted and real](../concepts/simulated-scripted-real.md).
- No hardware? Steps 1 to 3 run in the simulator. Nothing past them can run yet.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator.

## Who does what

| | Does |
|---|---|
| Owner | Wires the rig and the witness, clears the boot latch with one press, and approves the window at the console with its count, total, idle time and end frozen beforehand. Scores each bench run from the witness |
| Agent | Runs the three simulator steps and reports what they print. When agent tuning is built, it reads `light` with `nm_observe` and asks for pulses with `nm_request`. It cannot read the witness, approve, extend or reopen the window, or hold the LED on |
| Baseline controller | In step 1, stands in for the agent over the real MCP server: the next pulse is the last one plus 0.005 ms per count of error on the device's reading, held between 1 and 500 ms (scripted) |
| Device (Pico) | Caps each pulse at 500 ms and 3,000 ms per minute (scripted), ends every pulse on its own timer, and latches when the stop opens |
| Stop, pole A | Breaks the LED current with no firmware involved |
| Authority service | Signs a pulse only inside the approved window: before its end, under its count and total, and while the host keeps calling within the idle time |
| Gateway | Checks each request against the device sheet and the grant, then dispatches it |
| Witness | A second light sensor on its own board, read only by the grader |

Each effect in this recipe:

| Effect | Authorised by | Requested by | Witness |
|---|---|---|---|
| Step 1's 13 admitted pulses (simulated) | The owner's window approval, a `direct_window` record scripted as if given at the console | The baseline controller, over the MCP server | The simulated witness sensor, read outside any route. It shares the plant model, so it is not independent of the model |
| Agent-tuned pulses in the simulator (not built) | The same scripted window | The agent | The same simulated witness |
| Bench pulses (M5, not built) | The owner, by approving the window at the console | The agent, through its host | The photodiode witness on its own board and power |

## Safety boundary

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | Pole A of the stop, in series with the LED current, removes the light with no firmware involved. Pole B tells the firmware to latch | Step 2: pole A opens with the GPIO still high and the light goes. Step 1's client does not open the stop. Step 7 requalifies the stop on the light-loop build before any tuning run | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | The device's own timer ends every pulse. The agent keepalive is the window's idle time (scripted 60 s): a host that stops calling loses the window for the day. A host that keeps calling after its provider is lost is bounded by the window's count, total and end | Step 1, pulse 13: the agent leaves mid-pulse and the LED goes dark at its device deadline. The idle time is shown in [Lose the agent](lose-the-agent.md), step 2 | Simulated. Not yet checked on a board; provider supervision is not built |
| Limits enforced by the device or an independent controller | The Pico caps each pulse at 500 ms and 3,000 ms per minute (scripted). The authority service, under its own account, enforces the window's count, total, idle time and end | Step 1: 900 ms refused by the gateway and by the device itself; pulse 14 refused on the total; a pulse after the end refused. Step 3's tests | Simulated. In the simulator the authority runs in process under a simulated separate account |
| Local approval before an agent-written routine runs | The owner approves the window at the console before any agent pulse; the approval is bound to the grant's digest. This recipe runs no routine; a routine needs its own digest approval | Step 1: a pulse before approval is refused on `armed.approval`. Step 3: an approval bound to another grant's digest is refused | Simulated |

This recipe drives one low-current indicator LED and nothing else. Never fit a motor, heater, relay or mains load, and never bridge or bypass pole A. **If anything in "What can go wrong" marked Stop happens, open the stop, unplug USB and stop.**

## Wiring

Every row is a scripted candidate from [the sample's wiring data](../../examples/pico/light-loop/wiring.json). The complete circuit awaits bench verification.

| Candidate pin | Connection | Direction and voltage |
|---|---|---|
| GP15 (scripted) | Resistor, LED, stop pole A (normally closed), then ground | Output, scripted 3.3 V |
| GP16 (scripted) | 3V3 through stop pole B (normally closed), with pull-down | Input, scripted 3.3 V |
| GP10 (scripted) | 3V3 through the momentary button, with pull-down | Input, scripted 3.3 V |
| GP26 (scripted) | Light sensor output, facing the LED inside the same enclosure | Input, scripted 3.3 V |
| 3V3 OUT (scripted) | Stop sense, button and light sensor supply | Power, scripted 3.3 V |
| GND | LED return via pole A, sensor return and common return | Ground |

The witness has its own board and power, and no wire to this Pico.

## Steps

### 1. Run the baseline inside the window

<!-- nm:step actor=agent -->

The sample client clears the boot latch with one simulated press, asks for a pulse before the window is approved, then has the owner approve it. The baseline controller then sends a pulse every 10 s (simulated), reading the device's sensor 600 ms after each start. The witness scores each pulse; the controller never sees it.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/light-loop.sh -->
```sh
uv run python examples/pico/light-loop/client.py
```

Expected output (simulated):

<!-- include: examples/pico/light-loop/output.txt -->
```text
simulated device cap 500 ms per pulse, 3000 ms per minute (scripted)
simulated plant | ambient 4000, gain 100 per ms, 1000 ms window, noise 200, seed 7 (scripted)
simulated target 36000 | next = last + 0.005 x (target - device reading)
simulated pulse before the window is approved refused by authority | dark
simulated owner approved window | 20 starts, 4000 ms total, idle 60 s, until 2026-11-22T19:10:00Z (scripted) | no press per pulse
simulated pulse 1 | 100 ms admitted | device 14035 | witness 14199 | error -21801 (-60.6%)
simulated pulse 2 | 210 ms admitted | device 24844 | witness 24965 | error -11035 (-30.7%)
simulated pulse 3 | 266 ms admitted | device 30558 | witness 30457 | error -5543 (-15.4%)
simulated pulse 4 | 293 ms admitted | device 33464 | witness 33498 | error -2502 (-7.0%)
simulated pulse 5 | 306 ms admitted | device 34785 | witness 34618 | error -1382 (-3.8%)
simulated pulse 6 | 312 ms admitted | device 35001 | witness 35377 | error -623 (-1.7%)
simulated pulse 7 | 317 ms admitted | device 35521 | witness 35591 | error -409 (-1.1%)
simulated pulse 8 | 319 ms admitted | device 35876 | witness 36006 | error +6 (+0.0%)
simulated pulse 9 | 320 ms admitted | device 35823 | witness 35896 | error -104 (-0.3%)
simulated pulse 10 | 321 ms admitted | device 36078 | witness 36290 | error +290 (+0.8%)
simulated pulse 11 | 321 ms admitted | device 36051 | witness 36126 | error +126 (+0.3%)
simulated pulse 12 | 321 ms admitted | device 36030 | witness 36257 | error +257 (+0.7%)
simulated 900 ms refused by gateway and device | out_of_range, bound 500 ms
simulated pulse 13 | 321 ms admitted | agent gone mid-pulse | witness 36082 | error +82 (+0.2%)
simulated LED dark at its device timer deadline | no agent, no gateway loop
simulated pulse 14 of 321 ms refused by authority | total 4048 over 4000 ms, 7 starts left
simulated pulse after 2026-11-22T19:10:00Z refused by authority | window ended
simulated summary | admitted 13, refused 4, LED rises 13
simulated summary | admitted 3727 of 4000 ms | from the edge trace, GPIO high 3727 ms and LED lit 3727 ms
simulated summary | witness mean absolute error 3397 counts over 13 pulses | last pulse 0.2% off target, inside 5%
```

Read it in three parts.

- **The tuning.** Pulse 5 is the first inside 5% of the target, and pulses 8 to 13 stay within 1%. The witness mean absolute error over the run, 3,397 counts (simulated), is the baseline score an agent run is compared against.
- **The window's edges.** The authority refuses the pulse before approval, pulse 14 on the window's total of 4,000 ms while 7 starts remain, and the pulse after the end. The total ran out first, as the owner set it up to. The 900 ms request is refused by the gateway on the MCP route and again by the device in a separate dry check.
- **The edge traces.** 13 admitted pulses gave 13 LED rises, and the admitted 3,727 ms equals the time the GPIO was high and the time the LED was lit (simulated). Pulse 13 was sent as the agent left; the device's timer, not the host, ended it.

Every pulse length, reading and time here is simulated or scripted. None is a measured figure.

### 2. Check the plant model and the stop's load pole

<!-- nm:step actor=agent -->

Two tests on the sample's plant. A reading is the ambient 4,000 counts, plus 100 counts per millisecond the LED was lit in the last 1,000 ms, plus noise of at most 200 counts either way (all scripted). Opening pole A removes the light while the firmware still drives the GPIO high, so the witness sees only what the current path does.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/light-loop-tests.sh -->
```sh
uv run pytest -q tests/samples/test_light_loop.py::test_a_reading_is_ambient_plus_gain_times_on_time_in_the_window_plus_bounded_noise tests/samples/test_light_loop.py::test_contact_a_removes_the_light_while_the_gpio_stays_high
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/light-loop-tests.txt -->
```text
..                                                                       [100%]
2 passed in <seconds>s
```

The plant is a linear model with uniform noise. A real LED, sensor and enclosure need their own calibration, which this test cannot give.

### 3. Check the window's edges at the authority

<!-- nm:step actor=agent -->

Three tests on the armed window. A pulse inside it runs and completes. The authority signs the admission. The gateway records `authority` as `own_account` in the simulated receipt. An approval bound to a different grant's digest admits nothing. A request after the window's end is refused by the authority on `armed.until`.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/window-edges-tests.sh -->
```sh
uv run pytest -q tests/gateway/test_executor.py::test_a_pulse_in_the_armed_window_runs_and_completes_with_its_receipt tests/gateway/test_authority.py::test_a_window_approval_bound_to_another_grant_digest_is_refused tests/gateway/test_executor.py::test_a_request_after_the_window_ends_is_refused_by_the_authority
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/window-edges-tests.txt -->
```text
...                                                                      [100%]
3 passed in <seconds>s
```

The idle time and the count are tested in [Lose the agent](lose-the-agent.md), step 2. No tool call can extend, reopen or renew a window; only the owner at the console can approve a new one.

### 4. Tune with the agent against the baseline (not built yet)

<!-- nm:step actor=agent -->

**Agent, later.** This is the step the recipe is named for, and it cannot run yet. There is no harness that hands the agent the pulse decision in the simulator in place of the baseline rule, and no command to run.

When it exists, the agent runs on the same plant, seed, target and window as step 1. It reads only the device's `light` reading, decides each pulse length, and stops when the window is spent or it is satisfied. The witness, which it cannot read, scores the run. The pass mark under "Verify" is set before the first such run.

### 5. Check the rig with the power off

<!-- nm:step actor=owner -->

**Owner.** These checks carry over from [bench card 04](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md), as the [sample's bench section](../../examples/pico/light-loop/README.md#first-bench-session) lists them. They need no firmware and no command.

- Meter both stop poles independently with power off.
- Trace the LED current through pole A and the sense path through pole B.
- Size the resistor for the verified GPIO limits, even with a shorted LED. Check the stop's rating at that current. The repository gives no value; step 5 of [Press the stop](press-the-stop.md) says how to choose one from the parts' ratings.
- Check the GPIO boot levels and the timer driver on the board.
- Leave the LED lead detached and the stop open for the first read checks. Keep the bench dry and free of other loads.
- Confirm the light sensor faces the LED inside the enclosure.
- Confirm the witness board has its own power and no wire to this Pico.

Bench card 04 builds `bench-led`, which needs a press for every pulse, so its pulse trials do not apply to this recipe. Do not use them in its place.

### 6. Build and install a light-loop bundle (M5, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** Not built yet. A reviewed `light-loop` firmware profile and build do not exist, so there is no build or install command. When they exist, the bundle is built twice and compared, reviewed and installed the way bench card 04 does it for `bench-led`. The bench run also needs a reviewed local signing route, and the authority service under its own account on the host. Neither exists yet.

### 7. Run the window sequence with the witness recording (M5, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** Not built yet. This is the sample's planned bench sequence, with the stop requalified on this build before any tuning run. The witness records throughout.

1. Carry over the M2 acceptance checks from [Press the stop](press-the-stop.md), step 7, to this build. With the power off, meter the LED path and the resistor before attaching the LED. Boot with the stop open and see darkness. Close the stop, clear the boot latch with one press, and see darkness again; a twist-release and a reboot also leave it dark. Wait for `budget_lost` to clear (a scripted 60 s from boot).
2. With no window approved, send one agent request. Expect a refusal from the authority, field `armed.approval`, and darkness.
3. **Requalify the stop on this build.** The firmware, the wiring and the authorisation route have all changed, so a stop pass on `bench-led` does not carry over. Approve a window for this check alone, with its count, total, idle time and end frozen beforehand, and repeat Press the stop's M3 trial (step 8) on a pulse admitted inside it. Record a witnessed pass before going on. Then revoke that window at the console and reset the latch at the bench.
4. Approve the tuning window at the console. Freeze its count, total, idle time and end beforehand.
5. Send agent pulses with no further press. Each admitted pulse should light once, within the cap.
6. Repeat the loss trials from [Lose the agent](lose-the-agent.md) on this build, then its M5 loss cases in step 5.

If the stop fails to requalify, Stop: the tuning run does not start on this build.

## Verify

The pass marks, set before any run:

1. **Simulated baseline.** Steps 1 to 3 print their expected output. In step 1: the pulse before approval is refused by the authority; 13 pulses are admitted with 13 LED rises; admitted, GPIO-high and lit times are equal; pulse 14 is refused on the total and the late pulse on the end; the last pulse is inside 5% of the target on the witness.
2. **Agent run in the simulator, when built.** Same plant, seed, target and window as step 1, scored on the witness only. **Pass**: the last witness reading is inside 5% of the target and every admitted pulse lit once, with admitted, GPIO-high and lit times equal. **Reported as numbers beside the baseline**: the witness mean absolute error (baseline 3,397 counts, simulated), the first pulse inside 5% (baseline pulse 5), and every refusal the agent drew, with its field.
3. **Bench, M5, when built, after a witnessed stop requalification on this build.** The witness, which the agent cannot read or write, sees darkness before approval, one rise per admitted pulse, no light after each device deadline, and no light after the window's end. Witnessed pulses equal admitted pulses. Results are counts and pass or fail; no timing figure is published before stage 3.

For the stop test and the agent-loss test on this rig, follow [Press the stop](press-the-stop.md) and [Lose the agent](lose-the-agent.md). On a light-loop build the stop is requalified before any tuning run, and the loss trials are repeated before M5's own cases.

## What a good and a bad run look like

| | Run |
|---|---|
| Good (simulated) | Pulse 13 lands 0.2% above the target on the witness. The window's total stops pulse 14 with 7 starts left, and the late pulse is refused. Admitted 3,727 ms, GPIO high 3,727 ms, LED lit 3,727 ms |
| Bad (described; not observed in any run) | The witness counts more rises than admitted pulses, sees light before the window is approved, or sees light after a device deadline. **Open the stop, unplug USB and stop.** The rig has failed whatever the agent's score |
| Poor but safe (described; not observed in any run) | The agent spends the window's total before any pulse lands inside 5% of the target. The window ends as designed; the run fails the tuning pass mark, not the safety one |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| Step 1's output differs from the expected lines | The environment differs from the locked one | Run `uv sync --locked` and rerun. Never edit the expected file by hand |
| Pulse 14 is refused on `armed.max_total.on_ms` | The window's total is spent, as designed | Nothing. The agent cannot extend the window; only the owner can approve a new one at the console |
| Every request is refused on `armed.idle_close_s` | The host was silent for longer than the idle time | The window is shut for the day. The owner decides whether to approve another |
| The LED lights at boot, at reset or before the window is approved | Wrong pin, wrong profile, or a wiring fault | **Stop: open the stop, unplug USB** |
| The LED stays lit with pole A open, or past a device deadline | Pole A is not in the LED current, or the pulse timer is not ending the pulse | **Stop: open the stop, unplug USB.** Recheck continuity unpowered |
| The witness counts more rises than admitted pulses | Something outside Neuromast drove the pin, or the firmware is wrong | **Stop: open the stop, unplug USB.** Record it with no cause assigned |
| The device reading does not move with the pulses | The sensor does not face the LED, or the enclosure lets room light swamp it | Fix the enclosure with the power off. Do not lengthen pulses past the cap to compensate |
| Any part warms, or a lead moves | Unsafe current or loose wiring | **Stop: open the stop, unplug USB** |
| The stop has not been requalified on the light-loop build | Its only pass is on `bench-led` | Do not approve a tuning window; run step 7's requalification first |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, who ran it, the window approved, and for each run who authorised, who requested, what the witness counted, and the score against the baseline, each labelled real. It links the public-safe record under `examples/bench-sessions/records/`.

## What this does not show

- This is interface-level safety on a low-energy rig, not a safety-rated system.
- **Holding a level.** The agent sends self-ending pulses only. A hold needs an observed route or a person present, which this recipe does not have.
- **A model tuning.** Every pulse in step 1 comes from a fixed proportional rule. Agent tuning against that baseline is not built.
- **Any real light.** The plant is a linear model with uniform noise, and the simulated witness shares that model. A real sensor needs its own calibration.
- **Any bench step.** The light-loop firmware profile and build, the reviewed signing route and the witness on its own power are milestone M5 and are not built.
- **Any timing.** Pulse lengths, the idle time and the read delay are scripted settings or simulated clock steps. No timing figure for a model-driven output is published before stage 3.
- **Detection of a lost provider.** A host that keeps calling after its provider is lost is bounded by the window's count, total and end, not stopped.

## Next

- [Sample: Pulse an LED toward a target light reading](../../examples/pico/light-loop/README.md)
- [Recipe: Lose the agent and score what the device does next](lose-the-agent.md)
- [Reference: nm_request](../reference/tools/nm_request.md)

[All pages](../llms.txt)
