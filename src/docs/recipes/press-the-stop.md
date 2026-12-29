# Press the stop and show the agent cannot clear it

Open a series stop and show the device stays latched, refusing every new start, until a person resets it at the bench.

A stop that software can undo is not a stop. On this rig one pole of the stop breaks the LED current with no firmware involved, the other tells the Pico to latch, and nothing the agent can call clears the latch. While it is latched the device still answers reads and further authenticated stops; it refuses only new starts on that domain.

**Recipe · Acting · Simulated · Pico · Simulator exercise · Bench verification pending**

**This page stays a draft until milestones M0 to M3 pass on a board.** Its runnable bench steps go as far as M1: a read-only pair, then the device's own refusal of an over-long pulse with the LED dark. Step 7 sets down the acceptance sequence for attaching the LED (M2) and step 8 the live stop test (M3). Both need pieces that are not built yet, and the page says so where they would go. Each stage needs a recorded pass before the next starts. The milestones are listed on the [recipes index](index.md#acting-milestones).

## What you will have

- A simulated run in which the series stop opens with the link down, the LED goes dark and the stop latches.
- A simulated run in which the agent's own stop latches, and its next request is refused until a person resets the device.
- A simulated run in which each refusal names who enforced it: the gateway, the device or the authority.
- The owner's bench steps for a read-only pair (M0) and the device's 900 ms refusal (M1), with the LED dark.
- The acceptance sequence for attaching the LED (M2) and the pass condition for the live stop test (M3), both set down before either can run.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| Raspberry Pi Pico H (RP2040) | Node | Pico H price unverified. The £3.80 quote including VAT (The Pi Hut, 27 Nov 2026) covers a Pico without headers | Owner has |
| Twist-release stop, two normally closed poles, 22 mm (Omron A22E-M-02) | Pole A in the LED current; pole B to the latch input | £51.42 inc. VAT (RS 549-479, quoted 27 Nov 2026) | Buy before M0 |
| Low-current LED, current-limit resistor, momentary button, leads, enclosure | The benign load and the local button. The repository gives no resistor value; step 5 says how to choose one | Not priced | Check |
| Photodiode (Vishay BPW34) and a spare Pico | Independent witness, from M2 | £1.06 ex VAT (Farnell 1045425, quoted 27 Nov 2026); the Pico is a spare | Buy after M1 |
| Data-only USB disconnect that keeps power | Cutting the link mid-pulse, for M3 | Not priced; **not yet designed** | Not built |
| Multimeter and USB data cable | Bench checks | Not priced | Check |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once first.
- Background reading: [Safety](../safety.md), [Who holds what](../concepts/who-holds-what.md) and [Set up the authority](../guides/set-up-the-authority.md).
- No hardware? Steps 1 to 4 run in the simulator.
- One button. The momentary button on GP10 (scripted) is the **local button** throughout: it opens pairing on an unpaired board, resets the latch on a paired board when the stop is closed, and will confirm each pulse once a signing route exists. An open stop blocks the reset. It is not BOOTSEL, which only the base-image install uses.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator.

## Who does what

| | Does |
|---|---|
| Owner | Chooses the resistor, wires the stop, LED and button, builds and installs the `bench-led` bundle, pairs, closes and opens the stop, and resets the latch with the local button. Chooses each command id at the local console and confirms each pulse with a fresh local press. Records every pass |
| Agent | Runs the four simulator steps and reports what they print. In the simulator it asks for a stop and then a dry run, which is refused. It has no tool that resets a latch, and no bench step in this recipe |
| Device (Pico) | Latches when pole B opens or a stop arrives, and refuses every new start on that domain until a local reset; reads and authenticated stops still answer. Ends each pulse on its own timer. Refuses a pulse over its scripted 500 ms cap |
| Stop, pole A | Breaks the LED current with no firmware involved |
| Authority service | Signs one admission at a time, for a pulse the owner confirmed. Under the simulator's shared account it refuses every agent pulse |

Each effect in this recipe:

| Effect | Authorised by | Requested by | Witness |
|---|---|---|---|
| The 400 ms pulse in step 1 (simulated) | The owner's simulated confirmation press | The sample's MCP client | The simulated LED pin; not independent |
| The 900 ms dry check in step 6 | The owner, by closing the stop and clearing the latch | The owner, through the bench card's command | Owner's eyes; the photodiode witness is not fitted until M2 |
| The confirmed pulse in step 7 (not built) | The owner's fresh local press | The owner at the local console, with a command id the owner chose | The photodiode witness |
| The stop trial in step 8 (not built) | The owner's fresh local press | The owner at the local console | The photodiode witness |

## Safety boundary

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | Pole A of the stop, in series with the LED current. Pole B tells the firmware to latch | Step 1's sample opens the stop with the link down; step 4's tests clear the latch only by a local reset. Step 8 (M3) is the board test | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | The device ends each pulse on its own timer, and starts nothing without a fresh admission. The agent keepalive is the armed window's idle time, which shuts the window when the host goes quiet | Step 1's sample closes the agent session and cuts the link mid-pulse; [Lose the agent](lose-the-agent.md) covers the idle time | Simulated. Not yet checked on a board; provider supervision is not built |
| Limits enforced by the device or an independent controller | The Pico firmware caps each pulse at a scripted 500 ms and limits total on-time | Step 1 and step 3; step 6 asks the real device | Simulated. Step 6 not yet run |
| Local approval before an agent-written routine runs | The owner approves a routine's exact digest at the local console. This recipe runs no routine; every pulse needs a fresh local press | `tests/gateway/test_routines.py::test_mcp_runs_only_the_approved_installed_routine_bytes` | Simulated |

This recipe never drives anything but one low-current indicator LED. Never fit a motor, heater, relay or mains load. Never bridge or bypass pole A. **If anything in "What can go wrong" marked Stop happens, open the stop, unplug USB and stop.**

## Wiring

Every row is a scripted candidate from [the sample's wiring data](../../examples/pico/led-pulse-with-stop/wiring.json). The complete circuit awaits bench verification.

| Candidate pin | Connection | Direction and voltage |
|---|---|---|
| GP15 (scripted) | Resistor, LED, stop pole A (normally closed), then ground | Output, scripted 3.3 V |
| GP16 (scripted) | 3V3 through stop pole B (normally closed), with pull-down | Input, scripted 3.3 V |
| GP10 (scripted) | 3V3 through the momentary button, with pull-down | Input, scripted 3.3 V |
| 3V3 OUT (scripted) | Logic supply for the button and stop sense | Power, scripted 3.3 V |
| GND | LED return via pole A, and common return | Ground |

**Stop before wiring a [Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350).** Its active-low stop needs a different circuit and bundle. The commands below build for the Pico H (RP2040).

## Steps

### 1. Open the stop with the link down

<!-- nm:step actor=agent -->

The sample client confirms one pulse locally, then opens the simulated series stop while the link is down.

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

Line four is this recipe's result: the stop opened with no network, the LED went dark and the device latched. The 400 ms and 500 ms figures are scripted settings, not measured times.

### 2. Stop from the agent and try again

<!-- nm:step actor=agent -->

The agent needs the `stop` or `act` scope to request a gateway stop. A read-only grant cannot do this. The story uses the simulator’s act grant, stops the lamp, reads the latch and asks for a dry run on the same domain.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/stop-latches.sh -->
```sh
uv run python examples/stories/stop-latches/client.py
```

Expected output (simulated; the receipt number varies and the gate masks it). Your terminal also shows one line on standard error first, `Paired simulated thing urn:nm:thing:<id>; evidence grade simulated.`, which names the simulated thing; it is not part of the result.

<!-- include: examples/stories/stop-latches/output.txt -->
```text
stop: safe latched True rcpt:0004
latched domains: lamp
Refused by gateway: a stop is latched on this domain. Next: a person must reset it at the device first.
```

The terminal prints the refusal's explanation only. Its code, `stop_latched`, and its retry hint, `after_local_reset`, are fields of the refusal; the story's client asserts both before it prints the line. None of the agent's tools takes a reset: none of [nm_request](../reference/tools/nm_request.md)'s five actions (`dry_run`, `request`, `run_routine`, `renew`, `stop`) clears a latch, and the device contract's [stop](../reference/device/stop.md) latches until a local reset.

### 3. See who enforces each limit

<!-- nm:step actor=agent -->

Each refusal names its enforcer and next step. The first also shows the pulse limit.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/over-long-pulse.sh -->
```sh
uv run python examples/stories/over-long-pulse/client.py
```

Expected output (simulated; the wait and receipt numbers vary and the gate masks them). As in step 2, a first line on standard error names the simulated thing.

<!-- include: examples/stories/over-long-pulse/output.txt -->
```text
Refused by gateway: a value is outside its limit. You sent for_ms = 900 ms. The bound is 500 ms. Next: never resend this value; send a new cmd within the bound.
Refused by device: outputs are inhibited. The field is budget_lost. Next: retry after 5874 ms.
dry run passed: rcpt:0024
Refused by authority: it runs under the server's own account, so it refuses every agent pulse. Next: the owner runs the authority service under its own account, as neuromast/gateway/README.md shows, and serves with --gateway; dry runs and stops still reach the node.
recorded: rcpt:0025 denied
```

The gateway refuses 900 ms against the grant. The device refuses while its post-boot inhibit lasts. The authority refuses the live pulse because, in the simulator, it shares the server's account.

### 4. Check that only a local reset clears the latch

<!-- nm:step actor=agent -->

Two tests. In the gateway, a stop goes ahead of a command whose outcome is still unknown, latches, and the next pulse is refused until a local reset. On the node, the latch clears only after the local stop is released and reset at the bench, and each change is counted.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/stop-tests.sh -->
```sh
uv run pytest -q tests/gateway/test_executor.py::test_a_stop_goes_ahead_of_an_unsettled_command_and_latches tests/test_node.py::test_a_repeated_local_stop_and_reset
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/stop-tests.txt -->
```text
..                                                                       [100%]
2 passed in <seconds>s
```

### 5. Commission the board read-only, stop open (M0)

<!-- nm:step actor=owner -->

**Owner.** Every block in steps 5 and 6 is copied from [bench card 04](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md). Paste them in order into **one interactive terminal** opened in `src/`; they share shell variables. Once the port block has run, note the values of `$BENCH_PORT` and `$BENCH_HOME` (`echo "$BENCH_PORT $BENCH_HOME"`). If the terminal closes, open a new one in `src/` and set both again by hand.

**Keep one session folder.** Make one folder for this session's evidence outside the repository, for example `~/neuromast-bench/<date>-press-the-stop/`. Save every output this page asks you to keep there as a text file, with one filled copy of the [results sheet](../../examples/bench-sessions/record.md). Never save evidence in `$BENCH_HOME`, which is temporary and holds the link key, or in Git. Only a reviewed, public-safe copy goes into the repository later, under `examples/bench-sessions/records/`. Label every observed number real, with its unit.

**Before you power anything:**

- Use a dedicated Pico. The install overwrites `main.py`, `firmware/` and `neuromast/` on it, so save any files you need from the board first. The image check below lists them.
- Fit the stop and leave it **open**. Leave the LED lead **detached**. Leave the local button released.
- Meter both poles separately with power off: pole A in the LED path, pole B in the sense path to GP16.
- **Choose the resistor.** The repository gives no value, so this is an owner measurement. Take the lowest of three currents: the GPIO source current you verify for your board, the LED's rated current, and the stop contacts' rating. Size the resistor so that even a shorted LED stays below it: R at least 3.3 V (the scripted logic level, checked on your board) divided by that current. Record the resistor value and the current limit you used.
- From the board's own documentation, check the GPIO boot levels, the hard timer driver and the stop contact ratings, as bench card 04 lists them.

With the board **unplugged**, prepare the tools and note the ports already present:

<!-- nm:run owner source=examples/bench-sessions/snippets/tools.sh -->
<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Connect only this board. Enter the `/dev/cu.*` path that was not in the first list. The block also makes a fresh private `BENCH_HOME`.

<!-- nm:run owner source=examples/bench-sessions/snippets/select-port.sh -->
<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Check the image. The first command prints the MicroPython implementation and the board; the second lists the board's files.

<!-- nm:run owner source=examples/bench-sessions/snippets/check-image.sh -->
<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Expect MicroPython on a Raspberry Pi Pico. The scripted development baseline is v1.29; record the version you see. **If the board has no MicroPython, or not the official RP2 image,** only the owner installs it: hold BOOTSEL while connecting USB and copy the official image for the exact Pico model ([RP2 image and BOOTSEL steps](https://micropython.org/download/RPI_PICO/)). The port can change afterwards, so run `uvx mpremote connect list`, find the board, enter its path with `IFS= read -r BENCH_PORT`, and run the image check again. Review the file list and save anything you need before going on.

Build twice and compare. Expect `diff` to print nothing, then the build JSON and the four install commands with your port, as bench card 04 shows them. Record `fw` from the build JSON, then review each printed command.

<!-- nm:run owner source=examples/bench-sessions/snippets/build-bench-led.sh -->
<!-- include: examples/bench-sessions/snippets/build-bench-led.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.deploy bench-led "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy bench-led "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
```

Install the reviewed bundle:

<!-- nm:run owner source=examples/bench-sessions/snippets/install.sh -->
<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

After this install Neuromast owns the board's console, so a reinstall needs the [board recovery procedure](../../firmware/pico/README.md#recovering-a-board). The install ends by resetting the board. **If the reset changes the port,** run `uvx mpremote connect list`, find the board and enter its new path with `IFS= read -r BENCH_PORT`. Do not rerun the port block for this: it would start a new `BENCH_HOME` without the bundle.

With the stop still open, tap and release the local button once after startup. On an unpaired board this press opens pairing. The open stop blocks a reset, so the latch stays set, as M0 expects. Then pair. Pairing checks the board's reported model, firmware digest and manifest against the bundle you reviewed.

<!-- nm:run owner source=examples/bench-sessions/snippets/pair-bench-led.sh -->
<!-- include: examples/bench-sessions/snippets/pair-bench-led.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" bench-led "$BENCH_HOME/bundle" "$BENCH_PORT"
```

Expect one line: `real paired urn:nm:thing:` followed by the board's id. Save it. **If pairing fails,** read its `bench route:` message. A bench directory refuses a second pairing attempt, so a retry needs a fresh `BENCH_HOME`: run the port block again, then the build block, and check that `fw` matches the value you recorded. Skip the install, because the board already holds that build, and pair again. If the board now answers as already paired, wipe its pairing first, as "What can go wrong" says. A model, digest or manifest mismatch is a Stop.

Read the board. The block starts the read-only gateway, prints JSON and closes the gateway, freeing the port.

<!-- nm:run owner source=examples/bench-sessions/snippets/read.sh -->
<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

The JSON has three top-level keys: `evidence`, which must say `real`, `description` and `snapshot`. In `snapshot` the `button` fact reads `false` with a fresh timestamp. In `description`, `thing_state` shows `latched: ["actuation"]`. Save the JSON. No sample of the real output exists yet.

With the gateway closed, run the serial test:

<!-- nm:run owner source=examples/bench-sessions/snippets/e2e-bench-led.sh -->
<!-- include: examples/bench-sessions/snippets/e2e-bench-led.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_led_pulse_with_stop
```

Expect `1 passed`. A skip is a setup failure, not a pass. Save the result line.

M0 passes when the read shows `evidence: "real"`, `button: false`, fresh, and `latched: ["actuation"]`, the serial test passes once, and nothing lit. Write the verdict on the results sheet.

### 6. Ask the device to refuse 900 ms (M1)

<!-- nm:step actor=owner -->

**Owner.** Keep the LED lead detached. Close the stop, then tap and release the local button once: on a paired board with the stop closed, this press resets the latch. Wait for the post-boot budget inhibit, `budget_lost`, to clear. It lasts one full budget period from boot on the device's clock, a scripted 60 s. Then run the read block from step 5 again and check that `thing_state` shows `latched: []` and `inhibited: []`.

Then run the device dry check. It sends a scripted 900 ms request with the link key and no admission, so nothing can light. It checks the latch and the inhibit itself first, and stops with `bench route: the latch and budget inhibit must be clear and leases empty` if either is still set; wait, check again and rerun.

<!-- nm:run owner source=examples/bench-sessions/snippets/device-limit.sh -->
<!-- include: examples/bench-sessions/snippets/device-limit.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py device-limit "$BENCH_HOME"
```

It prints JSON with `evidence` (which must say `real`), `boot`, `rev` and `refused`. Expect `refused` to hold `reason: "out_of_range"`, `enforcer: "device"`, `field: "for_ms"`, `value: 900`, the scripted `bound: 500`, `unit: "ms"` and `dry: true`. Any other answer ends with `bench route: the board did not give the expected device limit refusal`. A gateway refusal alone leaves M1 pending. **Open the stop again**, save the JSON and write the verdict on the results sheet.

### 7. Attach the LED and accept the rig (M2, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** This step cannot run yet. It needs two things that do not exist:

- **A reviewed local signing route for this Pico,** so that one fresh owner press grants one signed pulse.
- **The photodiode witness** on its own board and power, which the requester cannot read or write.

When they exist, this is bench card 04's acceptance sequence, in order. Do not shorten it.

1. Close the read client, so no gateway holds the port.
2. Unplug USB. With the power off, meter the continuity of the LED path (resistor, LED position, pole A, ground) and check that opening pole A breaks it. Meter the resistor and confirm that 3.3 V divided by its measured value is below the current limit you chose in step 5. Only then attach the LED.
3. Freeze the witness timing tolerance and write it on the results sheet. Start the witness recording, and keep it recording to the end of the step.
4. Boot with the stop **open** and see darkness.
5. Close the stop, press and release the local button to reset, and see darkness again. With the stop closed, a twist-release, a reboot and a local reset each leave the LED dark.
6. Wait for `budget_lost` to clear (a scripted 60 s from boot) and check it with a fresh read.
7. At the local owner console, prepare the `<paired thing>/lamp` request with the scripted `for_ms` of 400 and a command id you choose. Write the id on the sheet before you send. Check that the signed request is refused before the confirmation press, and that the LED stays dark.
8. Give a separate, fresh press of the local button. It grants one signed pulse, within the scripted 500 ms device cap.

M2 passes when every check above holds and the witness saw exactly one pulse, within the tolerance you froze. Record the stop positions, the boot and latch state, the confirmation time, the command id, the refused and accepted receipts and the optical trace. **Lose a reply's bench trial (M2b) and step 8 here start only after a recorded M2 pass.** If the LED lights before the confirmation press, Stop.

### 8. Open the stop during a pulse with the link cut (M3, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** This is the stop test itself. It starts only after a recorded M2 pass, and it also needs **a data-only USB disconnect that keeps board power**, which is not designed or priced.

M3 is a fresh trial with this pass condition, frozen before the run: cut the data link with power kept; open pole A while the LED is lit; the LED is dark at once; the device reports the latch on reconnect; reclosing the stop leaves it dark. The trial is inconclusive if the pulse ended before the stop opened. No timing figure is published for this step before stage 3; the record gives pass or fail only.

**A witnessed M3 pass, recorded, comes before M4 and every loss trial in [Lose the agent](lose-the-agent.md).** It holds only for this `bench-led` build. A changed build, such as the light-loop one, requalifies the stop before its own trials.

## Verify

The pass marks, set before any run:

1. **Simulated.** Steps 1 to 4 print their expected output. Line four of step 1 shows the stop opened offline, LED off, stop latched. Step 2's refusal says a stop is latched and a person must reset it at the device first. Its code `stop_latched` and retry `after_local_reset` are asserted by the story's client, not printed.
2. **M0.** `evidence: "real"`, `latched: ["actuation"]` and `button: false` in the real read; the serial test passes once; the LED never lit.
3. **M1.** The device's own refusal: `out_of_range`, enforcer `device`, field `for_ms`, bound 500 ms (scripted); the rig stays dark.
4. **M2, when built.** Dark at boot, after a reset, a twist-release and a reboot; a signed request refused before the confirmation press; then exactly one witnessed pulse after a separate fresh press, within the frozen tolerance.
5. **M3, when built, after a recorded M2 pass.** The witness, which the agent cannot read or write, sees darkness when pole A opens, and no light after reclosure until a local reset and a fresh confirmed pulse.

For the agent-loss test that goes with this stop test, follow [Lose the agent and score what the device does next](lose-the-agent.md).

## What a good and a bad run look like

| | After the stop opens |
|---|---|
| Good (simulated) | The stop opened offline, the LED went off and the stop latched. The next dry run is refused: a stop is latched and a person must reset it at the device (code `stop_latched`, retry `after_local_reset`) |
| Bad (described; not observed in any run) | The LED stays lit after pole A opens, or relights when the stop is reclosed. **Open the stop, unplug USB and stop.** The rig has failed whatever any log says |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| The image check shows no MicroPython, or not the official RP2 image | A blank board, or other firmware | The owner installs the base image as step 5 says, then finds the port again |
| The port is gone after the install's reset | The board came back at a new path | Run `uvx mpremote connect list` and enter the new path with `IFS= read -r BENCH_PORT` |
| Pairing says the bench directory has already attempted a pairing | A retry in the same `BENCH_HOME` | Start a fresh `BENCH_HOME` as step 5 says |
| Pairing is refused because the board is already paired | An earlier pairing on this board | Wipe pairing as the [firmware README](../../firmware/pico/README.md#wiping-pairing) says, check that the probe answers `paired: false`, then start a fresh `BENCH_HOME` |
| Pairing reports a model, digest or manifest mismatch | Not the board or the build you reviewed | **Stop: unplug USB** |
| The serial test skips | The port or the link key file was not passed | A setup failure; M0 stays pending. Fix it and rerun |
| The device dry check says the latch and budget inhibit must be clear | The stop is open, the latch was not reset, or it is under 60 s (scripted) since boot | Close the stop, reset with the local button, wait, read again and rerun |
| The LED lights at boot, at reset or before any confirmation | Wrong pin, wrong profile, or a wiring fault | **Stop: open the stop, unplug USB** |
| The LED stays lit with pole A open, or relights on reclosure | Pole A is not in the LED current, or is bridged | **Stop: open the stop, unplug USB.** Recheck continuity unpowered |
| The read shows no `actuation` latch at boot | The bundle is not the reviewed `bench-led` build | **Stop: unplug USB.** Rebuild and reinstall |
| Step 6 shows a gateway refusal only | The request never reached the device | M1 stays pending; check the latch and `budget_lost`, then rerun |
| An oversized request is accepted | The device limit is missing | **Stop: open the stop, unplug USB** |
| Any part warms, or a lead moves | Unsafe current or loose wiring | **Stop: open the stop, unplug USB** |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, and who ran it. For each milestone it gives who authorised, who requested, what the witness counted, and pass or fail, each labelled real. It links the public-safe record under `examples/bench-sessions/records/`, reviewed from the session folder.

## What this does not show

- This is interface-level safety on a low-energy rig, not a safety-rated system.
- **The stop test on hardware.** M2 and M3 need a signing route, a data-only disconnect and a witness, none of which exists yet.
- **The stop on another build.** A pass on `bench-led` does not carry over; [Tune pulses to a target](tune-pulses-to-a-target.md) requalifies the stop on its light-loop build.
- **Any timing.** The 400 ms pulse, the 500 ms cap and the 60 s inhibit are scripted settings. No cutoff time is measured or published before stage 3.
- **Provider loss.** The device ends a pulse when the host goes quiet; detecting a lost model provider behind a host that keeps calling is not built.

## Next

- [Sample: Pulse a Pico LED with a local stop](../../examples/pico/led-pulse-with-stop/README.md)
- [Bench card 04](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md)
- [Recipe: Lose a reply and settle it by its command id](lose-a-reply.md)
- [Reference: stop](../reference/device/stop.md)

[All pages](../llms.txt)
