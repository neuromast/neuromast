# Read the room with Pico Enviro+

Read fresh room facts over MCP from a paired Pico Enviro+.

## What this proves

The live check covers the authenticated path from the five Enviro+ quantities to MCP.
Covering the light sensor tests its response to a local change. This session leaves sensor
accuracy, air-quality interpretation and a disconnected sensor for separate checks.

## Parts and wiring

Have a Pico Enviro+ Pack, a compatible Pico with correctly oriented headers and a USB data cable.
Seat the boards directly together with power removed. Check the exact revision and every
header row against the pin labels before seating the pack.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GP4 | Enviro+ BME688 and LTR-559 SDA through the header | Bidirectional, scripted 3.3 V | Check on the board |
| GP5 | Enviro+ BME688 and LTR-559 SCL through the header | Bidirectional, scripted 3.3 V | Check on the board |
| GP12 | Button A closes to ground | Active-low input, scripted 3.3 V | Check on the board |
| 3V3 OUT | Enviro+ supply through the header | Power, scripted 3.3 V | Check on the board |
| GND | Common return through the header | Ground, scripted 0 V | Check on the board |

Check on the board for BME688 at the scripted `0x77` or `0x76` and LTR-559 at the scripted
`0x23`. Check on the board for the three driver modules below.
[Wiring source](../pico/enviro-monitor/wiring.json) · [Sample](../pico/enviro-monitor/README.md).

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

Only the owner installs the base image if needed. For the Enviro+, use the Pimoroni UF2 matched to your Pico model. Enter BOOTSEL while connecting USB, copy that UF2 to the mounted drive, and wait for the board to reboot and enumerate as serial. The repository baseline is scripted MicroPython v1.29. The vendor build can report a different version. Record it and check all imports. [Pimoroni setup](https://github.com/pimoroni/pimoroni-pico/blob/main/setting-up-micropython.md) · [Pimoroni images](https://github.com/pimoroni/pimoroni-pico/releases).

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

The next command must print `Enviro+ imports OK`. Check on the board.

<!-- include: examples/bench-sessions/snippets/check-enviro.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import pimoroni_i2c, breakout_bme68x, breakout_ltr559; print("Enviro+ imports OK")'
```

## Build, review and install

Run the build block. It builds twice and compares every file, including the digest.
Record `fw` from the build JSON alongside the profile and source revision.
Continue only when the block succeeds and both builds agree.
The builder opens no serial port.

<!-- include: examples/bench-sessions/snippets/build-enviro-plus.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.deploy enviro-plus "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy enviro-plus "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
```

The builder prints the following command sequence with your paths. This transcript is scripted.

<!-- include: examples/pico/enviro-monitor/flash.txt -->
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

Tap Button A and release after startup to open the local pairing window. Leave it released during startup.
The owner runs [`bench_route.py`](bench_route.py) locally with exclusive use of the port. Pairing checks the board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-enviro-plus.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" enviro-plus "$BENCH_HOME/bundle" "$BENCH_PORT"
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

Repeat the snapshot if `warming_up` appears. When all room readings are fresh
and the gateway has closed, run the serial test with the board still connected.
The scripted target is one pass. Treat a skip as a setup failure.

<!-- include: examples/bench-sessions/snippets/e2e-enviro-plus.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_enviro_monitor
```

## Expect

Look for `"evidence": "real"`, observe scope only, healthy thing state and fresh measured
`temperature`, `humidity`, `pressure`, `gas_resistance` and `illuminance`.
Give the sensors time to settle if they report `warming_up`. Repeat the read with the
light sensor shaded by your hand. Compare the fresh illuminance to the unshaded reading.
IDs, times, ages and values vary with the board and room.

The sample's tested client is the Mac rehearsal. Run `uv run python examples/pico/enviro-monitor/client.py` from `src/` to see this literal simulated output.

<!-- include: examples/pico/enviro-monitor/output.txt -->
```text
simulated temperature 21.5 Cel | <age> ms | <thing>/temperature
simulated humidity 56 %RH | <age> ms | <thing>/humidity
simulated pressure 101300 Pa | <age> ms | <thing>/pressure
simulated gas_resistance 16000 Ohm | <age> ms | <thing>/gas_resistance
simulated illuminance 123.25 lx | <age> ms | <thing>/illuminance
simulated illuminance unknown / no_response
simulated still fresh after the fault: temperature, humidity, pressure, gas_resistance
```

## Stop if

If any item below occurs, unplug USB and stop.

- The header is offset, the board warms unexpectedly, or the port or image is ambiguous.
- A driver import fails, pairing rejects the bundle, or facts stay missing after settling.
- An output action appears, an unexpected load is attached, or the shaded light check fails.

## Keep evidence

Keep the image/version and digest, the pairing line, both MCP snapshots with their journal cursors and the e2e line. Record elapsed time from starting pre-flight through the pass. Fill in the [results sheet](record.md). Save the reviewed text in one session folder outside the repository; once you have cleared it, a public-safe copy goes under `examples/bench-sessions/records/`. Label every observed number real and retain its units. Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
