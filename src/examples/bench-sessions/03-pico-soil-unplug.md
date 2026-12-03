# Watch the Pico soil probe unplug and recover

Show that a disconnected probe loses its value while the paired Pico stays online.

## What this proves

The live check covers a valid count, a measured open-circuit band with the last good reading
retained, and a fresh reading after reconnect. A separate Mac rehearsal covers rule replay
and wake allowances. The live route leaves wake delivery, moisture calibration and any
watched-plant threshold for later.

## Parts and wiring

Have a Pico or PicoBricks carrier, the analogue probe, a board-side pull-down
or the Pico's internal one (see below), a meter, a USB data cable and dry and
drained-moist references.
Keep all loads disconnected and water away from electronics.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GP28 | Probe signal with a pull-down on the board side of the disconnect | ADC input, scripted 0 to 3.3 V | Check on the board |
| GP10 | Local active-high pairing button | Input, scripted 3.3 V logic | Check on the board |
| 3V3 OUT | Probe supply if rated for this rail | Power, scripted 3.3 V | Check on the board |
| GND | Probe and pull-down return | Ground, scripted 0 V | Check on the board |

Check on the board for the physical connector mapping and an ADC pin free of other circuitry.
The scripted selectable pins are GP26, GP27 and GP28. Check on the board for the
MicroPython ADC and `read_u16()`. Meter the supply and signal against common ground
before connecting the signal to the ADC.
[Wiring source](../pico/soil-watch/wiring.json) · [Sample](../pico/soil-watch/README.md)
· [Pin worksheet](../../docs/showcases/plant-bookcase/photographed-pins.md).

## Pre-flight

Open a terminal in `src/` at the checked-out repository. Keep this terminal for all commands.
Use a dedicated board with a recoverable, accessible MicroPython REPL.
Save files you need from the board privately before installing the bundle.

With the board unplugged, prepare the tools and note the existing ports.

<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Only the owner installs the base image if needed. Use the official RP2 MicroPython image for the exact Pico model and its BOOTSEL procedure. The scripted development baseline is MicroPython v1.29. Check on the board and record the installed version before the bundle. [Raspberry Pi Pico image and BOOTSEL steps](https://micropython.org/download/RPI_PICO/).
A Pico 2 W needs the `RPI_PICO2_W` image, `--board pico2w` on both build lines and an external pull-down on GP10 ([Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350)).

After checking the unpowered wiring, connect only this board by USB. Identify the new
`/dev/cu.*` entry by comparing both lists. Enter that complete path when prompted.

<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Confirm the board model and the MicroPython image in the REPL output. Review the file list before replacing anything.

<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Verify the actual carrier, ADC and button before powering the wired circuit.

## Establish the unplugged band

An open input floats, so open detection needs a pull-down. Choose one before
measuring, because the build must match what you measured:

- **Board-side resistor.** Answer `no` at the prompt and build without the flag.
- **The Pico's internal pull-down.** Answer `yes`. The block then sets the pull after
  creating the ADC, as the firmware does when built with `--soil-pull-down`. It replaces
  the external resistor for open detection. It is weak (roughly 50 to 80 kΩ, a
  datasheet figure, not measured here) and it also loads the probe, so measure the
  connected readings with it on.

The build records the choice in `pico-build.json`, so the firmware digest that pairing
checks also proves which wiring the bundle expects.

With a verified REPL and the chosen pull-down, run the next block in each condition.
Sample the connected dry and moist references. Then remove the probe at the planned
disconnect point while retaining board power and the pull-down. Use a safe connector
with no exposed energized conductors. Keep the probe wiring stable in each position.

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

### Check that the probe reaches the pin

Before you choose a ceiling, check that the probe gives the ADC pin a path at all. Run the
read-only wiring check below twice: with the probe unplugged, then with it in the moist
reference. It writes a small
script for your ADC pin into the bench directory, prints two commands, then runs them: the
check runs from the board's RAM, reads the pin with the internal pull-down and then with the
pull-up, and drives nothing and writes nothing to flash. The soft reset that follows is its
own `mpremote` command; chaining it onto another command in one call failed on the owner's
Mac (real, 27 Nov). Run it on a Pico H (RP2040) only. A board-side pull-down resistor is
itself a path to the pin: a low-value one can make even the unplugged run read `weak path`
or `connected`, so compare the two runs' medians as well as their verdicts.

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

- `connected, about N` in soil, and `open` or a clearly different median unplugged: the
  probe reaches the pin. Carry on.
- `open, no path to the pin` in soil: nothing drives the pin, so a ceiling cannot tell soil from
  unplugged. On 27 Nov the owner's probe in damp soil read a median of 288 with the
  pull-down and 65,535 with the pull-up (real), the same as an open socket. Stop and find the
  break (socket, cable, probe supply) before going on.
- `weak path, about N`: a high-resistance path. Record both medians and stop if the bands
  later overlap.

A scripted transcript for an open socket, with example paths:

<!-- include: examples/bench-sessions/snippets/wiring-check.txt -->
```text
mpremote connect /dev/verified-pico run /tmp/example-pico/wiring/wiring_check_gp28.py
mpremote connect /dev/verified-pico soft-reset
wiring check GP28 (read-only; nothing written to flash)
pull-down: median 288, range 288 to 288, 31 samples
pull-up: median 65535, range 65535 to 65535, 31 samples
open, no path to the pin
```

Record the ranges and raw counts and which pull-down you used. Use a ceiling at or
above the measured open band with margin below every connected sample. Stop if the
bands overlap or the signal is unstable. Reconnect the probe for the first paired read.

<!-- include: examples/bench-sessions/snippets/soil-ceiling.sh -->
```sh
printf '%s' 'Measured open-band ceiling with margin below all connected reads: '
IFS= read -r SOIL_OPEN_MAX
```

## Build, review and install

Run the build block. It builds twice and compares every file, including the digest.
Record `fw` from the build JSON alongside the profile and source revision.
Continue only when the block succeeds and both builds agree.
The builder opens no serial port.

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

The builder prints the following command sequence with your paths. This transcript is scripted.

<!-- include: examples/pico/soil-watch/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

Review the printed port and each command. With the board still at that port
and the REPL available, the owner can now run the reviewed copy and reset sequence.

<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

If reset changes the port, identify the board again. Update `BENCH_PORT` before pairing.
After this install Neuromast owns the console. Use the board's recovery procedure for a reinstall.

## Pair, read and check end to end

Tap and release the verified active-high button after boot. Pair with the probe connected and keep the boot button released at power-up.
The owner runs [`bench_route.py`](bench_route.py) locally with exclusive use of the port. Pairing checks the board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-picobricks-read-reduced.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" picobricks-read-reduced "$BENCH_HOME/bundle" "$BENCH_PORT"
```

Start the paired, read-only gateway over stdio using the client below.
It verifies board identity under the authenticated serial session, calls
`nm_describe` and `nm_observe`, prints JSON, then closes the gateway and frees the port.
Copy out the JSON or rerun the block for later observations.

<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

With the board still connected and the gateway closed, run the serial test.
The scripted target is one pass. Treat a skip as a setup failure.

<!-- include: examples/bench-sessions/snippets/e2e-picobricks-read-reduced.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_soil_watch
```

### The board's OLED

The default build leaves the OLED alone. Power-cycle the board to clear any
stock image the panel kept through reset. A later session can add `--status-oled` to
both build lines. The firmware then shows its own pairing, session, soil count and
state, and the last refusal on the screen. A moving spinner and uptime show the
loop is alive. Every frame is scripted and the panel is unverified. See the
[sample's status screen](../pico/soil-watch/README.md#optional-status-screen-on-the-board).
It is advisory: the gateway's read is the result.

## Expect

The serial test checks an integer `soil_raw` with the probe connected. Keep USB in
place and unplug the probe at the same point as in pre-flight. Run the client block
again in the same private bench directory. Expect `state: "unknown"`,
`why: "open_circuit"`, `value: null` and a separate `last_valid` with the last good
count and timestamp. Reconnect and run the client again. Expect `state: "fresh"`
with a new `observed` time. With the optional status build, the screen's soil row
reads `OPEN` with the raw count while unplugged and `FRESH` after reconnect (scripted). The producer stays the same across all three reads.
IDs, ages and counts vary. Keep the measured ceiling and the fixture's counts separate.

The sample's tested client is the Mac rehearsal. Run `uv run python examples/pico/soil-watch/client.py` from `src/` to see this literal simulated output.

<!-- include: examples/pico/soil-watch/output.txt -->
```text
simulated objective proposed
simulated replay passed with no excess wakes
simulated rule armed | objective active
simulated wake budget 1/hour and 1/day | 1 wake, 1 collapsed
simulated soil_raw unknown / open_circuit | last 27000
```

## Stop if

If any item below occurs, unplug USB and stop.

- The ADC voltage exceeds the verified reference, the probe rail is wrong, or anything warms unexpectedly.
- The wiring check reads `open, no path to the pin` with the probe in the moist reference.
- Connected readings overlap the open band, the pull-down does not stay on the board, the build's pull-down choice differs from the pre-flight one, or the button/port is ambiguous.
- An output appears, the fault is reported as a fresh count, or the probe fails to recover after reconnect.

## Keep evidence

Keep the three pre-flight raw ranges, the meter readings, chosen threshold and firmware digest, the three snapshots with their journal cursors, and the e2e line. Save any later wake as its own note or receipt with its origin. Fill in the [results sheet](record.md). Save the reviewed text in one session folder outside the repository; once you have cleared it, a public-safe copy goes under `examples/bench-sessions/records/`. Label every observed number real and retain its units. Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
