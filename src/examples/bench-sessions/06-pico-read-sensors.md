# Read every passive sensor on the PicoBricks

Read the soil probe, light sensor, potentiometer, SHTC3 and button from one paired Pico, with no output.

## What this proves

The live check covers the authenticated path from all six passive facts on the later
PicoBricks carrier to MCP: three raw ADC counts, temperature in `Cel` and relative
humidity in `%RH` from the SHTC3, and the button. Turning the potentiometer and shading
the light sensor test their response to a local change. This session leaves sensor
accuracy, moisture calibration, the IR receiver and every output for later.

## Parts and wiring

Have a Pico H seated in the later PicoBricks carrier with the SHTC3, the resistive soil
probe, a meter, a USB data cable and a pot of soil. Keep the motor, relay, buzzer and
every other load disconnected. Keep water away from the electronics.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GP26 | Potentiometer wiper (ADC0) | ADC input, scripted 0 to 3.3 V | Check on the board |
| GP27 | Onboard LDR divider (ADC1) | ADC input, scripted 0 to 3.3 V | Check on the board |
| GP28 | Soil probe socket (ADC2) | ADC input, scripted 0 to 3.3 V | Check on the board |
| GP10 | Local active-high button | Input with the internal pull-down, scripted 3.3 V logic | Check on the board |
| GP4 | I²C0 SDA to the SHTC3 at `0x70` | Bidirectional, scripted 3.3 V | Check on the board |
| GP5 | I²C0 SCL to the SHTC3 at `0x70` | Bidirectional, scripted 3.3 V | Check on the board |

The OLED (`0x3C`) and the motor driver (`0x22`) share I²C0. The firmware never scans
the bus and never addresses `0x22`; it reaches `0x3C` only in a `--status-oled` build.
Don't run `i2c.scan()` on this carrier either. The IR receiver on GP0 is out of scope.
[Firmware notes](../../firmware/pico/README.md#every-passive-sensor-picobricks-read-sensors).

## Pre-flight

Open a terminal in `src/` at the checked-out repository. Keep this terminal for all commands.
Use a dedicated board with a recoverable, accessible MicroPython REPL. The scripted
development baseline is MicroPython v1.29 on the official RP2 image.

<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Connect only this board by USB. Identify the new `/dev/cu.*` entry by comparing both lists.

<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Read the SHTC3's ID register at `0x70` only: wake, read the ID, sleep. An SHTC3
answers an ID whose bits `0x083F` read `0x0807`, followed by its CRC byte.

<!-- include: examples/bench-sessions/snippets/check-shtc3.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec "from machine import I2C, Pin; import time
i2c = I2C(0, sda=Pin(4), scl=Pin(5), freq=100000)
i2c.writeto(0x70, b'\x35\x17')
time.sleep_ms(1)
i2c.writeto(0x70, b'\xef\xc8')
data = i2c.readfrom(0x70, 3)
i2c.writeto(0x70, b'\xb0\x98')
print(hex(data[0] << 8 | data[1]), hex(data[2]))"
```

## Establish the open soil band

A resistive probe in air is an open circuit, so in air it reads the same as unplugged.
The GP28 socket floats when open, and a floating count can wander into the range of a
real reading. That would report an open probe as a fresh count. Unless you have fitted
a board-side pull-down on this socket, answer `yes` to use the Pico's internal one, and
answer the same way on every run: the block sets it after creating the ADC, exactly as the firmware does when built
with `--soil-pull-down`. An open probe then reads low (scripted: a few hundred counts).

The internal pull-down is weak (roughly 50 to 80 kΩ, a datasheet figure, not measured
here) and also loads the probe, so measure the soil readings with it on too. Enter `28`
at the first prompt. Run the block with the probe unplugged, then in air, then pushed
into the soil.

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
read-only wiring check below twice: with the probe unplugged, then with it pushed
into the soil. It writes a small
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

Choose a ceiling above every open and in-air count, with margin, and below every
count in soil, all with the same pull-down choice. Stop if the bands overlap.

<!-- include: examples/bench-sessions/snippets/soil-ceiling.sh -->
```sh
printf '%s' 'Measured open-band ceiling with margin below all connected reads: '
IFS= read -r SOIL_OPEN_MAX
```

## Build, review and install

Run the build block. It builds twice and compares every file, including the digest.
It adds `--soil-pull-down` when you answered `yes` above; the build JSON then shows
`"soil_pull_down": true`. Record `fw` from the build JSON with the profile and source
revision. Pairing checks that digest, so it also proves the pull-down choice.
The builder opens no serial port.

<!-- include: examples/bench-sessions/snippets/build-picobricks-read-sensors.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.deploy picobricks-read-sensors "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy picobricks-read-sensors "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
```

Review the printed port and each `mpremote` command, then run the reviewed copy and reset.

<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

If reset changes the port, identify the board again and update `BENCH_PORT`.
After this install Neuromast owns the console. Use the board's recovery procedure for a reinstall.

## Pair, read and check end to end

Tap and release the button after boot. Pair with the probe in the soil. Pairing checks the
board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-picobricks-read-sensors.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" picobricks-read-sensors "$BENCH_HOME/bundle" "$BENCH_PORT"
```

Start the paired, read-only gateway over stdio. It calls `nm_describe` and `nm_observe`,
prints JSON, then closes the gateway and frees the port.

<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

With the gateway closed, run the serial test. The scripted target is one pass.
Treat a skip as a setup failure.

<!-- include: examples/bench-sessions/snippets/e2e-picobricks-read-sensors.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_read_sensors
```

## Expect

Every fact reads `state: "fresh"`. `temperature` carries `Cel` and `humidity` carries
`%RH`. Turn the potentiometer or shade the light sensor and run the client block again:
`pot_raw` or `light_raw` moves. Lift the probe into the air and read again: `soil_raw`
reads `unknown` with `why: "open_circuit"` and a `last_valid` count. An SHTC3 NACK reads
`unknown` with `why: "no_response"`, and a bad CRC reads `why: "fault"`, each with
`last_valid`. The simulated rehearsal in `tests/samples/test_bench_sessions.py` covers
all three, with scripted values only.

## Stop if

If any item below occurs, unplug USB and stop.

- An ADC voltage exceeds the verified reference or anything warms unexpectedly.
- The wiring check reads `open, no path to the pin` with the probe in the soil.
- The SHTC3 ID does not match, the open and soil bands overlap, the build JSON's `soil_pull_down` differs from the pre-flight answer, or the button or port is ambiguous.
- An output pin changes, a motor or relay moves, or a fault is reported as a fresh value.

## Keep evidence

Keep the SHTC3 ID line, the pull-down choice, the three soil ranges and chosen ceiling, the firmware digest,
the snapshots with their journal cursors and the e2e line. Fill in the
[results sheet](record.md). Label every observed number real and keep its unit.
Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
