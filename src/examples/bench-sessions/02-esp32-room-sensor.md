# Read the ESP32 room sensor

Read die temperature and a door reed contact from a paired ESP32-C3.

## What this proves

The installed board supplies two fresh MCP facts over authenticated serial.
Chip temperature is local to the die. The contact reports whether the reed circuit
is open or closed.

## Parts and wiring

Have a plain ESP32-C3 development board with its BOOT button, a USB data cable,
a normally open dry reed switch and its magnet.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GPIO4 | Reed contact to GND via switch, with internal pull-up | Input, scripted 3.3 V logic | Check on the board |
| GPIO9 | Board BOOT button to ground for pairing after boot | Input, scripted 3.3 V logic | Check on the board |
| USB | Host console via native Serial/JTAG or UART0 bridge | Data and scripted 5 V supply | Check on the board |
| Internal die sensor | `esp32.mcu_temperature()` from the C3 image | Internal driver | Check on the board |

Confirm that GPIO4 is free on this board. Meter the switch while disconnected
and check that the magnet closes it. Wire it with USB unplugged. Photograph the
board legend, reed leads and magnet placement.
[Wiring source](../esp32/room-sensor/wiring.json) · [Sample](../esp32/room-sensor/README.md).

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

Only the owner installs the base image if needed. Use the MicroPython image and recovery procedure for the exact ESP32-C3 board and its flash. The scripted development baseline is MicroPython v1.29. Check on the board. [C3 image and installation steps](https://micropython.org/download/ESP32_GENERIC_C3/).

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

<!-- include: examples/bench-sessions/snippets/check-c3.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os, esp32; print(sys.implementation); print(os.uname()); print(esp32.mcu_temperature())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Match the image to the silkscreen and verify native USB Serial/JTAG on this first run. For a UART bridge, establish its image-specific baud and verify the host port before continuing. The live route preserves the tty baud. Check on the board. [ESP32 firmware and serial notes](../../firmware/esp32/README.md).

## Build, review and install

Run the build block. It builds twice and compares every file, including the digest.
Record `fw` from the build JSON alongside the profile and source revision.
Continue only when the block succeeds and both builds agree.
The builder opens no serial port.

<!-- include: examples/bench-sessions/snippets/build-room-sensor.sh -->
```sh
(
    set -eu
    uv run python -m firmware.esp32.deploy room-sensor "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.esp32.deploy room-sensor "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/esp32-build.json" "$BENCH_HOME/install.sh"
)
```

The builder prints the following command sequence with your paths. This transcript is scripted.

<!-- include: examples/bench-sessions/snippets/mpremote-esp32.txt -->
```text
mpremote connect /dev/verified-esp32 fs cp -r /tmp/example-esp32/bundle/firmware /tmp/example-esp32/bundle/neuromast :/
mpremote connect /dev/verified-esp32 fs cp /tmp/example-esp32/bundle/manifest.json /tmp/example-esp32/bundle/esp32-build.json :/
mpremote connect /dev/verified-esp32 fs cp /tmp/example-esp32/bundle/main.py :/main.py
mpremote connect /dev/verified-esp32 reset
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

Leave BOOT released during restart. Press and release BOOT after startup to open the pairing window.
The owner runs [`bench_route.py`](bench_route.py) locally with exclusive use of the port. Pairing checks the board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-room-sensor.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" room-sensor "$BENCH_HOME/bundle" "$BENCH_PORT"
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

<!-- include: examples/bench-sessions/snippets/e2e-room-sensor.sh -->
```sh
NEUROMAST_E2E_ESP32_PORT="$BENCH_PORT" NEUROMAST_E2E_ESP32_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    NEUROMAST_E2E_ESP32_PROFILE=room-sensor \
    uv run python -m pytest -q --board esp32 \
    'e2e/test_esp32_samples.py::test_esp32_discovery_and_reads[room-sensor-refs1]'
```

## Expect

Look for `"evidence": "real"`, observe scope only, a healthy thing and fresh measured
`temperature` in `Cel` and `contact` as `open` or `closed`. Run the MCP read with
the magnet away, then near, then away. Expect open, closed and open. Record all
three reads. A detached lead reads open. The final line below is a simulated GPIO
driver failure.

The sample's tested client is the Mac rehearsal. Run `uv run python examples/esp32/room-sensor/client.py` from `src/` to see this literal simulated output.

<!-- include: examples/esp32/room-sensor/output.txt -->
```text
simulated chip temperature: 34.5 Cel, age <masked>, from <thing>/temperature
simulated door contact: open, age <masked>, from <thing>/contact
simulated door contact: closed
simulated door contact: unknown (no_response), last closed state retained
```

## Stop if

If any item below occurs, unplug USB and stop.

- The board enters its loader, warms unexpectedly, or the console identity or baud is uncertain.
- The die read fails, pairing rejects the bundle, or either fact stays missing.
- An output action appears, the input has an external voltage, or the switch does not follow the magnet.

## Keep evidence

Keep the image/version and digest, pairing line, MCP snapshots with their cursors and the e2e line. Label temperature die temperature and keep the magnet position with each contact state. Fill in the [results sheet](record.md). Save the reviewed text in one session folder outside the repository; once you have cleared it, a public-safe copy goes under `examples/bench-sessions/records/`. Label every observed number real and retain its units. Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
