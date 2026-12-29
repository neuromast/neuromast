# Turn a bag of parts into a paired, read-only device

Build a read-only Pico bundle, replay the device contract, and pair a board that matches the bundle you reviewed.

A board you cannot identify should not feed readings to an agent. This recipe takes a Pico and a soil probe to a paired board. The gateway has checked the board's firmware digest, it exports no action, and every read is authenticated.

**Recipe · Read-only · Simulated · Pico · Simulator exercise · Bench verification pending**

## What you will have

- A scripted read-only bundle and the copy commands it prints, built without touching a board.
- A simulated replay of the device contract's golden vectors, with no failed check.
- A simulated rehearsal of pairing and a first authenticated read over a simulated serial port.
- The owner's bench steps that do the same with a real board, and a record of how long they took.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| Raspberry Pi Pico H (RP2040), bare or on a PicoBricks carrier | Node | Pico H price unverified. The £3.80 quote including VAT (The Pi Hut, 27 Nov 2026) covers a Pico without headers | Owner has |
| PicoBricks soil probe and a board-side pull-down | The one sensor this profile reads | Part of the PicoBricks kit; the pull-down is not priced | Owner has; check the resistor |
| Momentary push button and two leads, for a bare Pico | The local pairing button: between 3V3 OUT and GP10 (scripted), read with the Pico's internal pull-down. A bare Pico has no usable button of its own; BOOTSEL is not this button. On the PicoBricks carrier, check which on-board button reaches GP10 | Not priced | Check |
| Multimeter, USB data cable, a dry and a drained-moist reference pot | Bench checks and the probe's bands | Not priced | Check |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once before step 1. It is setup for both agent and owner, not a step, so it carries no step marker. Use a separate development environment if you rely on optional packages. A plain sync can remove the `boards` and `gpio` extras.
- Background reading: [Add a sensor board](../guides/add-a-sensor-board.md) and [Run a board session](../guides/run-a-board-session.md).
- No hardware? Steps 1 to 3 run the same checks in the simulator.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator, and 2 to 3 hours for a first bench session.

## Who does what

| | Does |
|---|---|
| Owner | Wires and meters the board, backs it up and checks its image, measures the probe's dry, moist and open bands, builds and reviews the bundle, installs it, presses the pairing button, runs the read and the serial test, and records the elapsed time |
| Agent | Runs the three simulator steps and reports what they print. It has no bench step in this recipe |
| Device (Pico) | Accepts pairing only inside a local window opened by a button press. Reports its model, firmware digest and manifest under an authenticated session. Exports no action |
| Authority service | Holds the pairing secret and the link key. The agent never sees either |
| Gateway | Before each read, checks that the board's authenticated model, firmware digest, manifest and refs match the bundle you reviewed. It refuses the route if any differ |

## Safety boundary

Read-only: nothing here drives an output.

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | The profile has no output to stop | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | There is no output to return to a safe state | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Limits enforced by the device or an independent controller | The manifest exports no action and the firmware initialises no output; step 1 checks the manifest | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Local approval before an agent-written routine runs | No routine can act on this profile | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[picobricks-read-reduced]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |

This recipe never switches a pump, relay or light. Keep every load disconnected and water away from the electronics. Do not swap in an acting profile without the four safety facts for that rig. **If anything in "What can go wrong" marked Stop happens, unplug USB and stop.**

## Wiring

For a [Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350), stop before the owner steps. Its image, bundle and pull-down requirements differ from this recipe.

Every row is a scripted candidate from [the sample's wiring data](../../examples/pico/soil-watch/wiring.json). The circuit shown here awaits a bench test. In the separate [Pico H RAM trial](../status.md#first-real-board-session) the button worked but the soil signal did not reach GP28.

| Candidate pin | Connection | Direction and voltage |
|---|---|---|
| GP28 (scripted) | Probe signal, with the pull-down to ground on the Pico side of the connector | ADC input, scripted 0 to 3.3 V |
| GP10 (scripted) | Local pairing button, active high: a momentary button to 3V3 OUT on a bare Pico | Input with internal pull-down, scripted 3.3 V |
| 3V3 OUT (scripted) | Probe supply, if the probe is rated for it | Power, scripted 3.3 V |
| GND | Probe and pull-down return | Ground |

## Steps

### 1. Build a read-only bundle without a board

<!-- nm:step actor=agent -->

The story builds the PicoBricks read-only bundle for a made-up port, checks that its manifest exports no action, and prints the copy commands.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/pico-bundle.sh -->
```sh
bash examples/stories/pico-bundle/bundle.sh
```

Expected output (scripted; the temporary folder differs on every run, and the gate masks it). On a Mac the folder starts with `/var/folders/…` or `/private/var/folders/…`, not `/tmp`:

<!-- include: examples/stories/pico-bundle/output.txt -->
```text
mpremote connect /dev/cu.usbmodem-example cp -r /tmp/tmp.k3JqXw0b/pico-bundle/firmware /tmp/tmp.k3JqXw0b/pico-bundle/neuromast :/
mpremote connect /dev/cu.usbmodem-example cp /tmp/tmp.k3JqXw0b/pico-bundle/manifest.json /tmp/tmp.k3JqXw0b/pico-bundle/pico-build.json :/
mpremote connect /dev/cu.usbmodem-example cp /tmp/tmp.k3JqXw0b/pico-bundle/main.py :/main.py
mpremote connect /dev/cu.usbmodem-example reset
```

These are examples of the four commands the owner reviews in step 5. Leave them unexecuted. Nothing was copied and no port was opened. The story prints the commands before checking `main.py` and the manifest. A failed file check can be masked by the final manifest check. In the temporary bundle folder from your run, verify that `main.py` exists and `manifest.json` has no actions.

### 2. Replay the device contract

<!-- nm:step actor=agent -->

The golden vectors replay the device contract against the simulated node. The Pico firmware in your bundle answers the same contract.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/conformance.sh -->
```sh
bash examples/stories/conformance/run.sh
```

Expected output (simulated):

<!-- include: examples/stories/conformance/output.txt -->
```text
Evidence grade simulated
Group         Pass  Fail  Skip
D               13     0     0
R                1     0     0
A                4     0     0
W                7     0     0
K               88     0     0
S                2     0     0
L                5     0     0
P                2     0     0
I                3     0     0
C                1     0     0
X               55     0     0
N                0     0     1
V                0     0     1
T                0     0     1
AR               0     0     1
placement        0     0     1
offline          0     0     1
wording          0     0     1
tools            0     0     1
gateway          0     0     1
host             0     0     1
console          0     0     1
authority        0     0     1
loss             0     0     1
spend            0     0     1
catalogue        0     0     1
```

No check fails. Each row is a test group. A skip is a check this route cannot run, such as one that needs bench evidence or a site check. [Run conformance](../guides/run-conformance.md) explains the report.

### 3. Rehearse the pairing and the first read

<!-- nm:step actor=agent -->

The bench rehearsal test builds the real bundle, pairs it over a simulated serial port with the bench card's own pair command, and reads.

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

Under `-q` the output is a single dot. The test asserts, without printing it, that pairing prints `simulated paired urn:nm:thing:<id>` and that the link-key file is private to the owner. It asserts that the read reports the bundle's firmware digest, observe scope only, no actions and health `ok`, and only the facts `soil_raw` and `button`, each fresh and measured. It runs the bench card's serial test against the same port, and then the unplug and reconnect check that the [soil recipe](soil-unplug.md) uses.

### 4. Prepare the bench and measure the probe

<!-- nm:step actor=owner -->

**Owner.** Every block in steps 4 to 6 is copied from [bench card 03](../../examples/bench-sessions/03-pico-soil-unplug.md). Paste them in order into **one interactive terminal** opened in `src/`; they share shell variables. Paste one block at a time and answer its prompt before pasting the next. Use zsh, the macOS default, or bash 5.1 or later. An older shell without bracketed paste can feed the next pasted line to a prompt (not tested here). Note the time you start: the elapsed time to the end of step 6 is part of the record.

Use a dedicated board with a MicroPython prompt you can reach. Check the wiring unpowered, and meter the probe supply and signal against common ground before connecting the signal to the ADC pin. The repository gives no expected voltage beyond the scripted 0 to 3.3 V range and no pull-down value, so record what you measure and the resistor you used.

With the board **unplugged**, prepare the tools and list the ports that already exist:

<!-- nm:run owner source=examples/bench-sessions/snippets/tools.sh -->
<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Connect only this board. The entry that is new in the second list is the board. On a Mac it looks like `/dev/cu.usbmodem…`. On Linux, such as a Pi or a Jetson, it is usually `/dev/ttyACM0`; enter that path even though the prompt says `/dev/cu.*`.

<!-- nm:run owner source=examples/bench-sessions/snippets/select-port.sh -->
<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Run `echo "$BENCH_HOME"` and write the folder down. It holds the bundle, the pairing state and the link key for the rest of the session. **Paste the port block above only once.** Its last line makes a new, empty `BENCH_HOME`, so pasting it again after a port change loses the bundle and the pairing. To change only the port, run `uvx mpremote connect list` to find the new path and set it, for example `BENCH_PORT=/dev/ttyACM1`.

Check the image and back up the board **before** installing anything. The first command prints the MicroPython version and the board model. The second lists the board's files.

<!-- nm:run owner source=examples/bench-sessions/snippets/check-image.sh -->
<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Copy any file you want to keep off the board with `uvx mpremote connect "$BENCH_PORT" cp :<name> <local path>`. Step 5 overwrites `main.py`, `firmware/` and `neuromast/` on it. If the version line is missing or the command cannot connect, find out why before installing anything: the port, the cable and a busy console fail the same way as a missing image. Only if the board has no MicroPython does the owner install the base image: the official MicroPython RP2 image for the exact Pico model ([Raspberry Pi Pico image and BOOTSEL steps](https://micropython.org/download/RPI_PICO/)). The repository's baseline is v1.29 (scripted). Record the version you install. If the board already runs a Neuromast bundle, follow [Recovering a board](../../firmware/pico/README.md#recovering-a-board) in the firmware README instead; it is unverified on hardware.

The bundle needs the probe's ADC pin and a ceiling for its open band. Run the next block **three times**, entering the same GPIO each time: with the probe in the dry reference, in the drained-moist reference, and removed at the planned disconnect point with board power and the pull-down kept. Disconnect at a connector with **no exposed live conductors**, so nothing energised can be touched, and keep the probe wiring still in each position. Each run prints ten raw counts (`read_u16`, 0 to 65535). The block also asks whether to use the Pico's internal pull-down instead; with the board-side pull-down this recipe uses, answer `no` every time. See [the soil pull-down](../../firmware/pico/README.md#the-soil-pull-down---soil-pull-down).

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

Now check that the probe reaches the pin at all. Run this block twice: with the probe removed, then in the drained-moist reference. It writes a read-only check for your pin into `BENCH_HOME`, prints two commands and runs them. The check runs from the board's RAM, reads the pin with the internal pull-down and then the pull-up, and drives nothing and writes nothing to flash. The soft reset is its own `mpremote` command, because chaining it onto another in one call failed on the owner's Mac (real, 27 Nov). Pico H (RP2040) only. The board-side pull-down is itself a path to the pin, so a low-value one can make even the removed run read `weak path` or `connected`: compare the two runs' medians as well as their verdicts.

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

`connected, about N` in the reference means the probe reaches the pin. `open, no path to the pin` in the reference means nothing drives it, so no ceiling can tell soil from a missing probe: on 27 Nov the owner's probe in damp soil read a median of 288 pulled down and 65,535 pulled up (real). **Stop** and find the break (socket, cable or probe supply). A scripted transcript for an open socket, with example paths:

<!-- include: examples/bench-sessions/snippets/wiring-check.txt -->
```text
mpremote connect /dev/verified-pico run /tmp/example-pico/wiring/wiring_check_gp28.py
mpremote connect /dev/verified-pico soft-reset
wiring check GP28 (read-only; nothing written to flash)
pull-down: median 288, range 288 to 288, 31 samples
pull-up: median 65535, range 65535 to 65535, 31 samples
open, no path to the pin
```

**Write down all three sets of ten counts** and both wiring-check medians. The shell keeps only the ceiling. Choose a ceiling at or above every open count, with margin below every dry and moist count, and record why. The repository gives no rule for the margin. **Stop if the bands overlap or the signal is unstable.** Reconnect the probe.

<!-- nm:run owner source=examples/bench-sessions/snippets/soil-ceiling.sh -->
<!-- include: examples/bench-sessions/snippets/soil-ceiling.sh -->
```sh
printf '%s' 'Measured open-band ceiling with margin below all connected reads: '
IFS= read -r SOIL_OPEN_MAX
```

### 5. Build twice, review and install

<!-- nm:step actor=owner -->

**Owner.** The build runs twice and compares every file, including the digest. It opens no serial port. Continue only if both builds agree and `diff` prints nothing. The block then prints one line of build JSON and the install commands. Record its `fw` field, `sha256:` followed by 64 hexadecimal characters, with the profile and the checkout revision.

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

The printed install commands have the same shape as step 1's, with your port and paths. Review the port and each command, then install. **After this, Neuromast owns the board's console.** Getting the prompt back is [Recovering a board](../../firmware/pico/README.md#recovering-a-board), unverified on hardware.

<!-- nm:run owner source=examples/bench-sessions/snippets/install.sh -->
<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

### 6. Pair, read and run the serial test

<!-- nm:step actor=owner -->

**Owner.** If the reset changed the port, set only `BENCH_PORT`, as in step 4. Keep the pairing button and BOOTSEL released while the board starts. The profile has no output, so nothing shows that startup has finished. The firmware waits a scripted 3 seconds after reset before its loop runs, and a button already held at that moment does not open pairing. So wait about 5 seconds after the port reappears (scripted figure plus margin; not timed on a board). Then tap and release the pairing button, and run the pair command within the scripted 60-second window.

<!-- nm:run owner source=examples/bench-sessions/snippets/pair-picobricks-read-reduced.sh -->
<!-- include: examples/bench-sessions/snippets/pair-picobricks-read-reduced.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" picobricks-read-reduced "$BENCH_HOME/bundle" "$BENCH_PORT"
```

On success it prints one line, `real paired urn:nm:thing:<id>`. Record the id. Errors start with `bench route: `.

**If pairing fails, find out why before trying again.** Each `BENCH_HOME` allows one pairing attempt, so a retry needs a new folder. But a new folder cannot unpair a board or repair an install. Ask the board first. `uv run neuromast pair --target "serial:$BENCH_PORT"` sends the same read-only probe the pair command sends, and changes nothing on the board or in `BENCH_HOME`. It prints one JSON line with `paired`, `window_ms`, `model`, `fw` and `manifest`, writes `Probe complete. Follow the board's bench card to pair locally.` to standard error and exits with status 1. This is expected. (Scripted from the code; this probe has not been run on a board.) Check the rows below in order and act on the first that matches.

| The probe says | What it means | Do this |
|---|---|---|
| `fw` differs from the `fw` you recorded in step 5 | The board is not running the bundle you reviewed: a bad or partial install | Do not retry pairing. Recover the console as in [Recovering a board](../../firmware/pico/README.md#recovering-a-board), make a new `BENCH_HOME`, rebuild and reinstall |
| `paired: true` | The board is still paired to an earlier bench folder | Wipe its pairing with the local button held from power-on, as in [Wiping pairing](../../firmware/pico/README.md#wiping-pairing). Probe again, and go on only when it says `paired: false` |
| `paired: false`, `window_ms` 0, and `fw` matches | The window closed, or the press came during startup | Retry as below |

To retry, make a new folder with `BENCH_HOME="$(mktemp -d)"` and paste the step 5 build block again. Skip the install if the new `fw` matches the probe's `fw`. Then wait for startup, tap the button and pair.

Read once through the paired, read-only gateway. The block prints JSON with three top-level keys: `evidence`, which must say `"real"`; `description`, whose `thing.actions` must be `{}`; and `snapshot`. The `soil_raw` and `button` facts are entries in `snapshot.facts`, each with `value`, `state`, `kind`, `observed` and `producer`. The journal cursor is `snapshot.cursor`. Save the output. No sample of real output exists yet.

<!-- nm:run owner source=examples/bench-sessions/snippets/read.sh -->
<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

With the gateway closed, run the serial test. It should print a dot and `1 passed`. One pass is the target; treat a skip as a setup failure.

<!-- nm:run owner source=examples/bench-sessions/snippets/e2e-picobricks-read-reduced.sh -->
<!-- include: examples/bench-sessions/snippets/e2e-picobricks-read-reduced.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_soil_watch
```

Note the finish time. Keep the image version, the meter readings and pull-down value, the three sets of raw counts and the ceiling, `fw`, the paired id, the read output with its `snapshot.cursor`, the serial test's result line and the elapsed time. Fill in the [results sheet](../../examples/bench-sessions/record.md), and save the outputs and the sheet together in the one evidence folder the sheet names. Label every observed number real, with its unit.

## Verify

The pass mark, set before the run:

1. Both builds agree, and `fw` is recorded before anything is installed.
2. Pairing prints one `real paired` line.
3. The read says `"evidence": "real"`, lists only `soil_raw` and `button`, and each is fresh and measured.
4. The serial test passes once, and nothing lights or moves at any point.
5. The three sets of raw counts from step 4 were recorded, and the open band sits apart from the dry and moist bands.

The check the agent cannot write: the owner compared the printed install commands with the bundle before installing. The gateway compares the board's authenticated digest with that same bundle on every read.

## What a good and a bad run look like

| | Pairing and first read |
|---|---|
| Good (simulated) | Step 3 passes: one paired line, a private link-key file, fresh measured `soil_raw` and `button` |
| Bad (described; not observed in any run) | The read fails with "authenticated board identity differs from the reviewed bundle". The board is not running what you reviewed. **Unplug USB and stop.** Rebuild into a new bench folder and reinstall before trying again |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| `diff` prints differences between the two builds | The build is not reproducible on this checkout | **Stop.** Do not install. Record the differences |
| "the unit must be unpaired, in its local window and match the approved bundle" | The window closed, the board is still paired, or the installed files are not the bundle you built | Probe the board and follow the table in step 6. A new `BENCH_HOME` alone fixes only the first cause |
| "this bench directory has already attempted a pairing" | A second try in the same folder | Probe the board first, as in step 6, then make a new `BENCH_HOME` and rebuild |
| "authenticated board identity differs from the reviewed bundle" | The installed files are not the bundle you built | **Stop: unplug USB.** Reinstall from a fresh build |
| The wiring check reads `open, no path to the pin` with the probe in the reference | The probe gives the pin no path: a broken socket, cable or probe supply, or a socket wired to another pin | **Stop: unplug USB.** Find the break before choosing a ceiling |
| The serial test is skipped | The port or link-key variable is not set | Treat as a setup failure; set both and rerun |
| Any output action appears, or anything lights, moves or warms | Wrong profile, wrong board or wrong supply | **Stop: unplug USB** |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, who ran it, `fw`, the paired id and the elapsed time, each labelled real. It links the public-safe record under `examples/bench-sessions/records/`.

## What this does not show

- **That the readings are right.** Pairing proves which firmware answers, not that the probe is calibrated.
- **A fault.** The [soil recipe](soil-unplug.md) unplugs the probe; this recipe stops at the first good read.
- **Recovery from a failed install, or the pairing wipe.** The firmware README's [recovery](../../firmware/pico/README.md#recovering-a-board) and [wipe](../../firmware/pico/README.md#wiping-pairing) steps are scripted and unverified on hardware.
- **Any hardware result, or how long it takes.** Pins, voltages and times are scripted or estimated until an owner has run the bench steps.

## Next

- [Recipe: Catch an unplugged soil probe and recover it](soil-unplug.md)
- [Story: Pico bundle](../../examples/stories/pico-bundle/README.md) and [Story: Conformance](../../examples/stories/conformance/README.md)
- [Bench card 03](../../examples/bench-sessions/03-pico-soil-unplug.md)
- [Reference: nm_describe](../reference/tools/nm_describe.md)

[All pages](../llms.txt)
