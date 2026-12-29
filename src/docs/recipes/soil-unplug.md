# Catch an unplugged soil probe and recover it

Show that a disconnected soil probe reads unknown beside its last good value, and reads fresh again once reconnected.

A probe that falls out of its connector must not keep reporting its last number as if it were current. Here the Pico reports the open circuit, the gateway keeps the previous reading beside it, and a new reading appears once the probe is back.

**Recipe · Read-only · Simulated · Pico · Simulator exercise · Bench verification pending**

## What you will have

- A simulated run in which an unplugged probe reads `unknown`, with the reason `open_circuit` and the last valid count.
- A simulated bench rehearsal that also checks the reading returns to `fresh` after reconnecting.
- The owner's bench steps for repeating the three reads on a real Pico.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| Raspberry Pi Pico H (RP2040), bare or on a PicoBricks carrier | Node, for the bench steps | Pico H price unverified. The £3.80 quote including VAT (The Pi Hut, 27 Nov 2026) covers a Pico without headers | Owner has |
| PicoBricks soil probe | Sensor | Part of the PicoBricks kit (£90 in the owner's inventory, not rechecked) | Owner has |
| Momentary button and two leads for a bare Pico H | Pairing button between 3V3 OUT and GP10 (scripted). On a carrier, verify which button reaches GP10 | Not priced | Check |
| Pull-down resistor on the board side of the connector | Makes an open circuit read low | Not priced; value chosen by measuring the probe | Check |
| Multimeter, USB data cable, a dry and a drained-moist reference pot | Bench checks | Not priced | Check |

- Software: this repository, Python 3.11 or later, and uv. Install uv with its standalone installer ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)) and check that `uv --version` works in your shell. On a Jetson the binary goes in `~/.local/bin`, which must be on `PATH`.
- **Run every command from `src/`.** Run `uv sync --locked` once before step 1. It is setup for both agent and owner, not a step, so it carries no step marker. Use a separate development environment if you rely on optional packages. A plain sync can remove the `boards` and `gpio` extras.
- Background reading, not a required step: [Quickstart](../quickstart.md), and for the bench steps [Your first Pico](../tutorials/first-pico.md).
- For the bench steps the Pico must already run MicroPython (step 4 checks). Installing that image is the one thing this page leaves to another: the "Pre-flight" section of [bench card 03](../../examples/bench-sessions/03-pico-soil-unplug.md).
- No hardware? Steps 1 to 3 run the same checks in the simulator.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator, and 2 to 3 hours for a first bench session.

## Who does what

| | Does |
|---|---|
| Owner | Everything on the bench: wires and meters the probe, measures the unplugged band, reviews and installs the firmware, presses the pairing button, runs the three reads, unplugs and reconnects the probe |
| Agent | Runs the three simulator steps and reports what they print. It has no bench step in this recipe |
| Device (Pico) | Reads the ADC. A count at or below the owner's ceiling is reported as no value, with the reason `open_circuit`. It exports no action |
| Gateway | Marks the fact `unknown` and attaches `last_valid`: the previous value and the time it was observed, taken from its own fact history. The Pico does not supply these |

## Safety boundary

Read-only: nothing here drives an output.

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | The profile has no output to stop | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | There is no output to return to a safe state | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Limits enforced by the device or an independent controller | The manifest exports no action and the firmware initialises no output | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Local approval before an agent-written routine runs | No routine can act on this profile | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |

This recipe never switches a pump, relay or light. Keep pump and relay loads disconnected and water away from the electronics. **If anything in "What can go wrong" marked Stop happens, unplug USB and stop.**

## Wiring

Every row is a scripted candidate from [the sample's wiring data](../../examples/pico/soil-watch/wiring.json). The circuit shown here awaits a bench test. In the separate [Pico H RAM trial](../status.md#first-real-board-session) the button worked but the soil signal did not reach GP28.

| Candidate pin | Connection | Direction and voltage |
|---|---|---|
| GP28 (scripted) | Probe signal, with the pull-down to ground on the Pico side of the connector | ADC input, scripted 0 to 3.3 V |
| GP10 (scripted) | Local pairing button, active high | Input, scripted 3.3 V |
| 3V3 OUT (scripted) | Probe supply, if the probe is rated for it | Power, scripted 3.3 V |
| GND | Probe and pull-down return | Ground |

For a [Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350), stop before the owner steps. It needs a different bundle and an external GP10 pull-down. The RAM wiring check is for a Pico H only.

**Which way the count runs.** In the fixtures a higher count is a drier pot (28000 is dry). An unplugged probe reads low, near zero, because of the pull-down. So the open band sits *below* every connected reading. Check this on your own probe in step 4; do not assume it.

## Steps

### 1. See the fault in the simulator

<!-- nm:step actor=agent -->

The sample client arms a soil watch and then pulls the simulated probe.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/soil-watch.sh -->
```sh
uv run python examples/pico/soil-watch/client.py
```

Expected output (simulated):

<!-- include: examples/pico/soil-watch/output.txt -->
```text
simulated objective proposed
simulated replay passed with no excess wakes
simulated rule armed | objective active
simulated wake budget 1/hour and 1/day | 1 wake, 1 collapsed
simulated soil_raw unknown / open_circuit | last 27000
```

The last line is the fault. The count 27000 is fixture data, not a moisture reading.

### 2. Compare a dry pot with an unplugged probe

<!-- nm:step actor=agent -->

Put the two snapshots side by side so that "dry" and "missing" cannot be confused.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/probe-states.sh -->
```sh
uv run python examples/stories/probe-states/client.py
```

Expected standard output (simulated). The time on the last line varies from run to run, and the gate masks it. A pairing notice may also appear on standard error.

<!-- include: examples/stories/probe-states/output.txt -->
```text
soil_raw    dry pot       unplugged probe
value       28000         null
state       "fresh"       "unknown"
why         -             "open_circuit"
last_valid  -             28000
kind        "measured"    "measured"
simulated   true          true
unplugged last_valid: {"value": 28000, "observed": "2026-11-23T03:55:00.784Z"}
```

The dry pot has a value and is fresh. The unplugged probe has no value. Its `last_valid` appears only because the same gateway home saw the dry pot first.

`last_valid` is an object with a value and the time it was observed. The table row shows only its value; the last line shows the whole object. The unplugged fact carries these fields, each from a named component:

| Field | Unplugged value (simulated) | Comes from |
|---|---|---|
| `value` | `null` | Device: the count was at or below the ceiling |
| `why` | `"open_circuit"` | Device |
| `state` | `"unknown"` | Gateway, from the device's missing value |
| `last_valid` | `{"value": 28000, "observed": <time>}` | Gateway, from its own fact history |
| `producer` | `urn:nm:thing:<id>/soil_raw` | Gateway, from the paired thing's identity |
| `kind`, `simulated` | `"measured"`, `true` | Gateway, from the description and the route |

[Facts and evidence](../concepts/facts-and-evidence.md) explains every field.

**Three fixture counts appear on this page and they are unrelated.** Step 1's sample uses 27000 as its last good count. This step's dry pot is 28000. Step 3's test reconnects at 20000. None is a measurement.

### 3. Rehearse the bench session, including recovery

<!-- nm:step actor=agent -->

The sample client stops at the fault. Recovery is checked by the bench rehearsal test, which builds the real bundle, pairs over a simulated serial port, unplugs and reconnects.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/bench-picobricks.sh -->
```sh
uv run pytest -q "tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]"
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/bench-picobricks.txt -->
```text
.                                                                        [100%]
1 passed in <seconds>s
```

Under `-q` the output is a single dot. The test asserts three reads without printing them: a fresh, measured count; then `unknown`, `open_circuit`, a null value and a `last_valid` equal to the first read; then `fresh` again at 20000 simulated counts. Its serial test checks that the first count is an integer.

### The simulator rehearsal is done

You have finished the simulator part when all three of these hold:

1. Step 1's last line reads `simulated soil_raw unknown / open_circuit | last 27000`.
2. Step 2's table shows the unplugged probe with value `null`, state `"unknown"`, why `"open_circuit"` and `last_valid` 28000.
3. Step 3 prints `1 passed`.

Without a board, stop here. An agent stops here in any case: steps 4 to 6 are the owner's optional bench procedure, for repeating the three reads on a real Pico.

### 4. Find the port and measure the unplugged band

<!-- nm:step actor=owner -->

**Owner.** Every block in steps 4 to 6 is copied from [bench card 03](../../examples/bench-sessions/03-pico-soil-unplug.md). Paste them in order into **one interactive terminal** opened in `src/`. They share shell variables, so they do not work if saved and run as separate scripts. Paste one block at a time and answer its prompt before pasting the next. Use zsh, the macOS default, or bash 5.1 or later. An older shell without bracketed paste can feed the next pasted line to a prompt (not tested here).

**Before you power anything.** Use a dedicated board. Step 5 overwrites `main.py`, `firmware/` and `neuromast/` on it, so save any files you need from the board first. Check the wiring unpowered. Meter the probe supply and the signal against common ground before connecting the signal to the ADC pin. The repository gives no expected voltage beyond the scripted 0 to 3.3 V range, so record what you measure. The repository gives **no pull-down value**: choose one by measuring your probe and record the value you used.

With the board **unplugged**, prepare the tools and list the ports that already exist:

<!-- nm:run owner source=examples/bench-sessions/snippets/tools.sh -->
<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Now connect only this board by USB. The entry absent from the first list is the board. On a Mac it looks like `/dev/cu.usbmodem…`. On Linux, such as a Pi or a Jetson, it is usually `/dev/ttyACM0`; enter that path even though the prompt says `/dev/cu.*`. Enter its full path:

<!-- nm:run owner source=examples/bench-sessions/snippets/select-port.sh -->
<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Run `echo "$BENCH_HOME"` and write the folder down; it holds the bundle, the pairing state and the link key. **Paste the port block above only once.** Its last line makes a new, empty `BENCH_HOME`, so pasting it again after a port change loses the bundle and the pairing. To change only the port, run `uvx mpremote connect list` and set it, for example `BENCH_PORT=/dev/ttyACM1`.

Confirm the board runs MicroPython and look at its files before replacing anything. The first command prints the version and board model; the second lists the files. Copy any file you want to keep with `uvx mpremote connect "$BENCH_PORT" cp :<name> <local path>`. If this fails, you know only that the check failed. The cause could be the port, the cable, a busy console or a missing image; stop and find out which. If the board does need an image, only the owner installs it: the official RP2 image for your exact Pico model (scripted baseline v1.29), as the bench card's "Pre-flight" describes.

<!-- nm:run owner source=examples/bench-sessions/snippets/check-image.sh -->
<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Read ten raw counts (`read_u16`, 0 to 65535). Run this three times: probe in the dry reference, in the drained-moist reference, and unplugged at the connector with board power and the pull-down kept. Unplug at a connector with **no exposed live conductors**, and keep the probe wiring still in each position. The block also asks whether to use the Pico's internal pull-down instead; with the board-side pull-down this recipe uses, answer `no` every time. See [the soil pull-down](../../firmware/pico/README.md#the-soil-pull-down---soil-pull-down).

<!-- nm:run owner source=examples/bench-sessions/snippets/soil-preflight.sh -->
<!-- include: examples/bench-sessions/snippets/soil-preflight.sh -->
```sh
printf '%s' 'Verified ADC GPIO number: '
IFS= read -r SOIL_ADC_GPIO
printf '%s' 'Use the internal pull-down instead of a board-side resistor (yes or no): '
IFS= read -r SOIL_PULL
SOIL_PULL_DOWN=
PULL=
case "$SOIL_ADC_GPIO" in
    26|27|28)
        # The pull is set after the ADC, as the firmware does with --soil-pull-down.
        if [ "$SOIL_PULL" = yes ]; then
            SOIL_PULL_DOWN=1
            PULL="; Pin($SOIL_ADC_GPIO, Pin.IN, Pin.PULL_DOWN)"
        fi
        uvx mpremote connect "$BENCH_PORT" exec \
            "from machine import ADC, Pin; import time; a = ADC($SOIL_ADC_GPIO)$PULL
for _ in range(10):
    print(a.read_u16())
    time.sleep_ms(100)"
        ;;
    *) printf '%s\n' 'Stop: select a supported, independently verified Pico ADC GPIO.' >&2 ;;
esac
```

**Write down all three sets of ten counts.** Verify needs the connected band later, and the shell keeps only the ceiling.

Now check that the probe reaches the pin at all. Run this block twice: with the probe unplugged, then in the drained-moist reference. This read-only check runs from the board's RAM: it reads the pin with the internal pull-down, then with the pull-up, and drives nothing and writes nothing to flash. The block writes the check for your pin into `BENCH_HOME`, prints the two commands, then runs them. The soft reset is its own `mpremote` command, because chaining it onto another in one call failed on the owner's Mac (real, 27 Nov). Run it only on a Pico H (RP2040). The board-side pull-down is itself a path to the pin: a low-value one can make even the unplugged run read `weak path` or `connected`, so compare the two runs' medians as well as their verdicts.

<!-- nm:run owner source=examples/bench-sessions/snippets/wiring-check.sh -->
<!-- include: examples/bench-sessions/snippets/wiring-check.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.wiring "${SOIL_ADC_GPIO:?}" "$BENCH_HOME/wiring" \
        --port "${BENCH_PORT:?}" > "$BENCH_HOME/wiring.sh"
    cat "$BENCH_HOME/wiring.sh"
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/wiring.sh"
)
```

`connected, about N` in the reference, with `open` or a clearly different median unplugged, means the probe reaches the pin. `open, no path to the pin` means nothing drives it: on 27 Nov the owner's probe in damp soil read a median of 288 pulled down and 65,535 pulled up (real), the same as an open socket. **Stop** and find the break (socket, cable or probe supply) before choosing a ceiling. `weak path, about N` is a high-resistance path; record both medians. A scripted transcript for an open socket, with example paths:

<!-- include: examples/bench-sessions/snippets/wiring-check.txt -->
```text
mpremote connect /dev/verified-pico run /tmp/example-pico/wiring/wiring_check_gp28.py
mpremote connect /dev/verified-pico soft-reset
wiring check GP28 (read-only; nothing written to flash)
pull-down: median 288, range 288 to 288, 31 samples
pull-up: median 65535, range 65535 to 65535, 31 samples
open, no path to the pin
```

Choose a ceiling at or above the unplugged counts, with margin below every connected count. The repository gives **no rule for how much margin**. It is your judgement, so record the ceiling and why. **Stop if the bands overlap or the signal is unstable.** Reconnect the probe.

<!-- nm:run owner source=examples/bench-sessions/snippets/soil-ceiling.sh -->
<!-- include: examples/bench-sessions/snippets/soil-ceiling.sh -->
```sh
printf '%s' 'Measured open-band ceiling with margin below all connected reads: '
IFS= read -r SOIL_OPEN_MAX
```

Use the three sets of direct `read_u16` counts as the independent check for step 6. They precede installation. The separate wiring check uses `firmware.pico.wiring`.

### 5. Build, review, install and pair

<!-- nm:step actor=owner -->

**Owner.** The build runs twice and compares the results; it opens no serial port. Continue only if it succeeds. Record `fw` from the printed build JSON, with the profile and the checkout revision.

<!-- nm:run owner source=examples/bench-sessions/snippets/build-picobricks-read-reduced.sh -->
<!-- include: examples/bench-sessions/snippets/build-picobricks-read-reduced.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.deploy picobricks-read-reduced "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy picobricks-read-reduced "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
```

The build prints the install commands with your port and paths. They should have this shape (scripted example; not run on hardware):

<!-- include: examples/pico/soil-watch/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

Review the port and each command. Then install. **After this, Neuromast owns the board's console.** To reinstall anything else, use the board's own recovery procedure.

<!-- nm:run owner source=examples/bench-sessions/snippets/install.sh -->
<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

If the reset changes the port, set only `BENCH_PORT`, as in step 4. Keep the button and BOOTSEL released at power-up, and the probe connected. The profile has no output, so nothing shows that startup has finished. The firmware waits a scripted 3 seconds after reset before its loop runs, and a button already held then does not open pairing. So wait about 5 seconds after the port reappears (scripted figure plus margin; not timed on a board). Then tap and release the pairing button, and run the pair command within the firmware's 60-second window (scripted constant; not timed on a board). Pairing checks the board's model, firmware digest and manifest against the bundle you reviewed.

<!-- nm:run owner source=examples/bench-sessions/snippets/pair-picobricks-read-reduced.sh -->
<!-- include: examples/bench-sessions/snippets/pair-picobricks-read-reduced.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" picobricks-read-reduced "$BENCH_HOME/bundle" "$BENCH_PORT"
```

On success it prints one line, `real paired urn:nm:thing:<id>`. Record the id. Errors start with `bench route: `.

**If pairing fails, find out why before trying again.** Each `BENCH_HOME` allows one attempt; a second try in the same folder is refused with "this bench directory has already attempted a pairing". The error "the unit must be unpaired, in its local window and match the approved bundle" has three causes: the window closed, the board is still paired to an earlier folder, or the installed files are not the bundle you built. A new folder fixes only the first. Probe the board and act on its answer as in step 6 of the [parts recipe](parts-to-paired-device.md#6-pair-read-and-run-the-serial-test). The firmware reference covers the [pairing wipe](../../firmware/pico/README.md#wiping-pairing) and [recovering a board](../../firmware/pico/README.md#recovering-a-board). Both are scripted and unverified on hardware. If either does not go as described, stop and record what happened.

### 6. Read, unplug, read, reconnect, read

<!-- nm:step actor=owner -->

**Owner.** Run this read block with the probe connected. It prints JSON with three top-level keys, `evidence` (which must say `real`), `description` and `snapshot`, then closes the gateway. The `soil_raw` fact is an entry in `snapshot.facts`, with the fields shown in step 2, including `producer`. The journal cursor is `snapshot.cursor`. Save each of the three outputs to a file. No sample of the real output exists yet.

<!-- nm:run owner source=examples/bench-sessions/snippets/read.sh -->
<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

With the probe still connected and the gateway closed, run the serial test. It should print a dot and `1 passed`. One pass is the target; treat a skip as a setup failure.

<!-- nm:run owner source=examples/bench-sessions/snippets/e2e-picobricks-read-reduced.sh -->
<!-- include: examples/bench-sessions/snippets/e2e-picobricks-read-reduced.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_soil_watch
```

Keep USB in place. Unplug the probe at the same point as in step 4 and run the read block again. Reconnect it and run the read block a third time.

**Keep this evidence:** the three sets of raw counts, the meter readings, the pull-down value, the ceiling and firmware digest, the paired id, the three read outputs with their `snapshot.cursor` values, and the serial test's result line. Label every observed number real, with its unit. Fill in the [results sheet](../../examples/bench-sessions/record.md), and save the outputs and the sheet together in the one evidence folder the sheet names. Keep credentials, and photos of people or rooms, out of Git.

## Verify

The pass mark, set before the run:

1. Connected: `soil_raw` is an integer, `state` is `fresh`, and the count lies inside the connected band from step 4.
2. Unplugged: `state` is `unknown`, `why` is `open_circuit`, `value` is null, and `last_valid` holds the count and time from read 1.
3. Reconnected: `state` is `fresh` with a new `observed` time.
4. The `producer` is the same in all three reads, and no output action appears at any point: `description.thing.actions` stays `{}` and nothing lights or moves.

The check the agent cannot write: the owner pulled the connector, and the raw counts from step 4 were read straight from the ADC before Neuromast was installed.

## What a good and a bad run look like

| | Read 2, probe unplugged |
|---|---|
| Good (simulated) | `value: null`, `state: "unknown"`, `why: "open_circuit"`, `last_valid: {"value": 28000, "observed": "<time>"}` |
| Bad (an open socket gave a fresh count in a separate [Pico H RAM trial](../status.md#first-real-board-session)) | `value: <a count>`, `state: "fresh"`: the fault is reported as a reading. **Unplug USB and stop.** The run has failed, whatever any summary says. Recalibrating is a new session, and it needs a recovered REPL before step 4 can run again |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| The unplugged probe reads as a fresh count | The ceiling is below the real open band, or the pull-down is not on the board side | **Stop: unplug USB.** Do not adjust and continue. Step 4 reads the ADC through the MicroPython REPL, which the installed firmware has taken over. A new session first needs the REPL recovered: [Recovering a board](../../firmware/pico/README.md#recovering-a-board), unverified on hardware |
| Unplugged counts overlap connected counts, or the signal is unstable | The pull-down is missing, too weak, or on the probe side of the connector | **Stop: unplug USB.** Fault detection cannot work until the connector's presence can be sensed |
| The probe stays `unknown` after reconnecting | A lead moved, or the connector is not seated | **Stop: unplug USB.** Recheck the wiring unpowered |
| The ADC voltage is above the verified reference, the probe rail is wrong, or anything warms | Wrong supply | **Stop: unplug USB** |
| An output appears, or the button or port is ambiguous | Wrong profile or board | **Stop: unplug USB** |
| The wiring check reads `open, no path to the pin` with the probe in the reference | The probe gives the pin no path: the socket, cable or probe supply is broken, or the socket is not wired to this pin. On 27 Nov the owner's probe in damp soil did this (real) | **Stop: unplug USB.** Find the break before choosing a ceiling |
| The serial test is skipped | The port or link-key variable is not set | Treat as a setup failure; set both and rerun |
| No `last_valid` in read 2 | This gateway home did not see a good read first | Make read 1 in the same `BENCH_HOME` |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, and who ran it. It also gives the three reads and the measured bands and pull-down value with units, each labelled real. It links the public-safe record at `examples/bench-sessions/records/<date>-03-soil-unplug.md`.

## What this does not show

- **A probe that is connected but wrong.** A biased or drifting probe stays `fresh`. This recipe catches a missing signal only.
- **Wake delivery on the real route.** The watch, its replay and its wake budget run in the simulator only.
- **Moisture.** Raw counts are not calibrated, and no watering threshold is set. The counts 20000, 27000 and 28000 are fixture data.
- **Any hardware result.** Pins, voltages and the open band are scripted until an owner has run the bench steps.

## Next

- [Sample: Watch a PicoBricks soil probe](../../examples/pico/soil-watch/README.md)
- [Bench card 03](../../examples/bench-sessions/03-pico-soil-unplug.md), with the evidence to keep
- [Recipe: Turn a bag of parts into a paired, read-only device](parts-to-paired-device.md)
- [Reference: nm_observe](../reference/tools/nm_observe.md)

[All pages](../llms.txt)
