# Read the ESP32-C3 bench button with the LED disconnected

Verify the paired button route and boot latch while leaving C3 actuation for a later session.

## What this proves

The morning check verifies model and bundle identity, authenticated button readings
and the reported boot latch. Keep the external LED electrically disconnected.
The simulated sample exercises the LED and stop. A real C3 pulse, its VM-stall
behavior and physical timing remain separate follow-up work.

## Parts and wiring

Have a plain ESP32-C3 board, USB data cable and momentary button.
For later pulse work, also have the low-current LED, resistors, meter and two-pole
latching stop. For the unloaded first power-up, fit only the button and, if verified,
the separate sense contact. Keep the load pole open and the LED lead off the output.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GPIO3 | Momentary button to ground with internal pull-up | Input, scripted 3.3 V logic | Check on the board |
| GPIO10 | Scripted 1 kΩ resistor, NC stop pole A and LED anode in series. Scripted 10 kΩ pull-down to ground. | Output, scripted 3.3 V logic | Check on the board |
| GPIO1 | NC stop pole B to ground with internal pull-up. Open reads high. | Input, scripted 3.3 V logic | Check on the board |
| GND | LED cathode, button, sense contact and pull-down returns | Return, scripted 0 V | Check on the board |
| USB | Host console via native Serial/JTAG or UART0 bridge | Data and scripted 5 V supply | Check on the board |

Check on the board for C3 boot/strapping behavior, the output pull-down, both
contact ratings, the serial console and the timer driver. Keep strap controls released
during startup. Use the external button for pairing.
[Wiring source](../esp32/c3-button-led/wiring.json) · [Sample](../esp32/c3-button-led/README.md).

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

<!-- include: examples/bench-sessions/snippets/build-c3-button-led.sh -->
```sh
(
    set -eu
    uv run python -m firmware.esp32.deploy c3-button-led "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.esp32.deploy c3-button-led "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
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

With the series stop open and LED detached, press and release the external button after boot. Keep the button released for the first read and e2e.
The owner runs [`bench_route.py`](bench_route.py) locally with exclusive use of the port. Pairing checks the board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-c3-button-led.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" c3-button-led "$BENCH_HOME/bundle" "$BENCH_PORT"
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

<!-- include: examples/bench-sessions/snippets/e2e-c3-button-led.sh -->
```sh
NEUROMAST_E2E_ESP32_PORT="$BENCH_PORT" NEUROMAST_E2E_ESP32_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    NEUROMAST_E2E_ESP32_PROFILE=c3-button-led \
    uv run python -m pytest -q --board esp32 \
    'e2e/test_esp32_samples.py::test_esp32_discovery_and_reads[c3-button-led-refs0]'
```

## Expect

The MCP JSON reports a healthy paired board and a fresh `button` fact.
Expect `false` released and `true` when held during a repeat read.
Keep the stop open during this gesture so it cannot clear the latch.
Check that `thing_state.latched` contains `actuation`. The serial test checks
authenticated reads on the same boot. IDs and observation times vary.

The sample's tested client is the Mac rehearsal. Run `uv run python examples/esp32/c3-button-led/client.py` from `src/` to see this literal simulated output.

<!-- include: examples/esp32/c3-button-led/output.txt -->
```text
simulated button released
simulated local confirmation required
simulated gateway and device refused overlong pulse (scripted cap 500 ms)
simulated owner-confirmed LED on
simulated agent loss left LED off at the pulse deadline
simulated local stop latched across contact reclosure
simulated serial loss left LED off at the pulse deadline
```

## Later owner-only pulse

Use the [Pico witness table](04-pico-led-pulse-with-stop.md#owner-only-pulse-and-physical-witnesses)
for the physical series stop with control data absent and power retained, the dark
boot/release/reset, agent loss, and the device's over-limit refusal.
Use the C3 wiring above and the C3's press-and-release gestures.
The fixed device dry check in that card also accepts the C3 profile.
The owner confirms the first pulse. The acting route and exact local approval
are prerequisites. Any agent-written routine requires approval of its digest at the owner console.
The scripted C3 pulse cap is `500 ms` and the scripted budget is `5% per minute`.
The ESP32 timer callback requires a responsive VM. A watchdog timeout alone gives
no verified cutoff time. The series contact cuts current independently.
Keep the live pulse verdict pending today.
[ESP32 cutoff details](../../firmware/esp32/README.md#output-cutoff).

## Stop if

If any item below occurs, unplug USB and stop.

- Power-up enters the loader, the port or image is ambiguous, or the board heats unexpectedly.
- Model or digest differs, the latch clears with the stop open, or the button read fails.
- The LED is connected during the morning check, or an output becomes accessible via MCP.

## Keep evidence

Keep the image/version and digest, released and held MCP snapshots and cursors, the latch value and e2e line. If tested later, save the same receipt and physical witness evidence as for the Pico, with C3-specific timings. Fill in the [results sheet](record.md). Save the reviewed text in one session folder outside the repository; once you have cleared it, a public-safe copy goes under `examples/bench-sessions/records/`. Label every observed number real and retain its units. Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
