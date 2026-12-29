# Read the room sensors and catch one that stops answering

Read five room quantities from a Pico Enviro+ and see a silent light sensor reported as unknown, not as its last value.

A sensor that stops answering on its bus must not leave its last number standing as if it were current. Here the Pico reports the silent sensor as `no_response`, the gateway marks the fact `unknown`, and the other four quantities stay fresh.

**Recipe · Read-only · Simulated · Pico · Simulator exercise · Bench verification pending**

## What you will have

- A simulated read of temperature, humidity, pressure, gas resistance and light, each with its unit, age and producer.
- A simulated fault in which the light sensor stops answering and reads `unknown / no_response`.
- A simulated rehearsal of the owner's pairing and first read for this board.
- The owner's bench steps for reading a real Enviro+, with a hand-shade check on the light sensor.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| Pimoroni Pico Enviro+ Pack | Room sensors: BME688 and LTR-559 (scripted identifiers) | Not priced | Owner has |
| Raspberry Pi Pico (RP2040) with headers in the right orientation | Node | £3.80 inc. VAT (The Pi Hut, quoted 27 Nov 2026) for a Pico without headers, which then need soldering | Owner has |
| USB data cable | Power and link | Not priced | Check |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once before step 1. It is setup for both agent and owner, not a step, so it carries no step marker. Use a separate development environment if you rely on optional packages. A plain sync can remove the `boards` and `gpio` extras.
- Background reading: [Your first Pico](../tutorials/first-pico.md) and [Facts and evidence](../concepts/facts-and-evidence.md).
- No hardware? Steps 1 and 2 run the same checks in the simulator.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator, and about 2 hours for a first bench session.

## Who does what

| | Does |
|---|---|
| Owner | Seats the boards, backs up the board and checks its image, installs the vendor MicroPython image only if the checks show it is needed, builds and installs the bundle, presses Button A to pair, runs the reads and shades the light sensor by hand |
| Agent | Runs the two simulator steps and reports what they print. It has no bench step in this recipe |
| Device (Pico) | Reads the sensors over I²C. A sensor that does not answer is reported with no value and the reason `no_response`. It exports no action |
| Gateway | Marks that fact `unknown` and attaches `last_valid` from its own fact history. It computes nothing from the gas reading |

## Safety boundary

Read-only: nothing here drives an output.

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | The profile has no output to stop | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | There is no output to return to a safe state | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |
| Limits enforced by the device or an independent controller | The manifest exports no action and the firmware initialises no output | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]` asserts the paired description has the observe scope only and no actions; `tests/firmware/test_boards.py::test_enviro_reports_pimoroni_values_and_has_no_outputs` checks the firmware drives nothing | Simulated. Not yet checked on a board |
| Local approval before an agent-written routine runs | No routine can act on this profile | `tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]` asserts the paired description has the observe scope only and no actions | Simulated. Not yet checked on a board |

This recipe never drives an output. Do not unplug a sensor from a powered board to test the fault: the real fault test needs a fixture, which is not built. **If anything in "What can go wrong" marked Stop happens, unplug USB and stop.**

## Wiring

The Enviro+ seats directly onto the Pico header. Every row is a scripted candidate from [the sample's wiring data](../../examples/pico/enviro-monitor/wiring.json). The complete circuit awaits bench verification.

| Candidate pin | Connection | Direction and voltage |
|---|---|---|
| GP4 (scripted) | SDA to the room sensors | Bidirectional, scripted 3.3 V |
| GP5 (scripted) | SCL to the room sensors | Bidirectional, scripted 3.3 V |
| GP12 (scripted) | Button A closes to ground | Active-low input, scripted 3.3 V |
| 3V3 OUT (scripted) | Sensor supply at the header | Power, scripted 3.3 V |
| GND | Common return at the header | Ground |

## Steps

### 1. Read the room, then silence the light sensor

<!-- nm:step actor=agent -->

The sample client reads all five quantities, then takes the simulated light sensor off the bus and reads again.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/enviro-monitor.sh -->
```sh
uv run python examples/pico/enviro-monitor/client.py
```

Expected output (simulated):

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

The second-last line is the fault. The client prints `<age>` and `<thing>` itself, so there is nothing to mask. It also asserts, without printing them, that the silent fact's value is null and that its `last_valid` holds the earlier 123.25 lx. The last line reports a further check: after the fault, the client reads temperature, humidity, pressure and gas resistance again, with newer `observed` times, and each is still fresh with its unit and fixture value. The five values are fixture data, not measurements of any room.

### 2. Rehearse the pairing and the first read

<!-- nm:step actor=agent -->

The bench rehearsal test builds the Enviro+ bundle, pairs it over a simulated serial port with bench card 01's pair command, reads and runs its serial test.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/bench-enviro.sh -->
```sh
uv run pytest -q "tests/samples/test_bench_sessions.py::test_bench_pair_live_route_and_board_e2e_on_pty[enviro-plus]"
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/bench-enviro.txt -->
```text
.                                                                        [100%]
1 passed in <seconds>s
```

Under `-q` the output is a single dot. The test asserts, without printing it, that pairing prints `simulated paired urn:nm:thing:<id>` and leaves a link-key file private to the owner. The read must report the bundle's firmware digest, observe scope only, no actions and health `ok`. It must hold exactly the five room facts and `button`, each fresh and measured. The serial test must then pass once on the same port.

### 3. Back up the board and check its image

<!-- nm:step actor=owner -->

**Owner.** Every block in steps 3 to 5 is copied from [bench card 01](../../examples/bench-sessions/01-pico-enviro-read.md). Paste them in order into **one interactive terminal** opened in `src/`; they share shell variables. Paste one block at a time and answer its prompt before pasting the next. Use zsh, the macOS default, or bash 5.1 or later. An older shell without bracketed paste can feed the next pasted line to a prompt (not tested here). Note the time you start.

Use a dedicated board with a MicroPython prompt you can reach. Seat the boards together with power removed, and check every header row against the pin labels. With the board **unplugged**, prepare the tools and list the ports that already exist:

<!-- nm:run owner source=examples/bench-sessions/snippets/tools.sh -->
<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Connect only this board by USB. The entry that is new in the second list is the board. On a Mac it looks like `/dev/cu.usbmodem…`. On Linux, such as a Pi or a Jetson, it is usually `/dev/ttyACM0`; enter that path even though the prompt says `/dev/cu.*`.

<!-- nm:run owner source=examples/bench-sessions/snippets/select-port.sh -->
<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Run `echo "$BENCH_HOME"` and write the folder down. It holds the bundle, the pairing state and the link key for the rest of the session. **Paste the port block above only once.** Its last line makes a new, empty `BENCH_HOME`, so pasting it again later loses the bundle and the pairing. If the port changes, run `uvx mpremote connect list` to find the new path and set only the port, for example `BENCH_PORT=/dev/ttyACM1`.

Check the image and back up the board **before** installing anything. The first command prints the MicroPython version and the board model. The second lists the board's files.

<!-- nm:run owner source=examples/bench-sessions/snippets/check-image.sh -->
<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Copy any file you want to keep off the board with `uvx mpremote connect "$BENCH_PORT" cp :<name> <local path>`. Step 4 overwrites `main.py`, `firmware/` and `neuromast/` on the board. Then check the vendor drivers. The next command must print `Enviro+ imports OK`.

<!-- nm:run owner source=examples/bench-sessions/snippets/check-enviro.sh -->
<!-- include: examples/bench-sessions/snippets/check-enviro.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import pimoroni_i2c, breakout_bme68x, breakout_ltr559; print("Enviro+ imports OK")'
```

Decide from what the two checks printed:

- **Both pass.** Record the version and model, and go on to step 4. No image install is needed.
- **An `ImportError` names one of the three modules, or the version line shows plain MicroPython.** The board needs the vendor image. Only the owner installs it, after the backup above. The base image is the Pimoroni MicroPython release for the Raspberry Pi Pico (RP2040). Pick the asset built for the plain Pico, not the Pico W or Pico 2 build. Hold BOOTSEL while connecting USB, copy that UF2 to the drive that mounts, and wait for the board to come back as a serial port. Bench card 01's "Pre-flight" links [Pimoroni's setup steps and releases](https://github.com/pimoroni/pimoroni-pico/blob/main/setting-up-micropython.md). The repository's baseline is MicroPython v1.29 (scripted); the vendor build may report another version, so record it. If the port changed, set only `BENCH_PORT`, then run both checks again.
- **The command cannot connect, times out or reports a busy port.** That is the port, the cable or the console, not the image. Do not install an image. Close anything else using the port, check the path, and run the checks again. If the board already runs a Neuromast bundle, its console is taken over: follow [Recovering a board](../../firmware/pico/README.md#recovering-a-board) in the firmware README, which is unverified on hardware.

### 4. Build twice, review and install

<!-- nm:step actor=owner -->

**Owner.** The build runs twice and compares every file, including the digest. It opens no serial port. Record `fw` from the printed build JSON.

<!-- nm:run owner source=examples/bench-sessions/snippets/build-enviro-plus.sh -->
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

The block prints one line of build JSON, then the install commands. Record the `fw` field, `sha256:` followed by 64 hexadecimal characters. The commands have the shape below (scripted example; not run on hardware), with your port and paths.

<!-- include: examples/pico/enviro-monitor/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

Review the printed port and each command, then install. **After this, Neuromast owns the board's console.** Getting the prompt back is [Recovering a board](../../firmware/pico/README.md#recovering-a-board), unverified on hardware.

<!-- nm:run owner source=examples/bench-sessions/snippets/install.sh -->
<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

### 5. Pair, read, then shade the light sensor and read again

<!-- nm:step actor=owner -->

**Owner.** If the reset changed the port, set only `BENCH_PORT`, as in step 3. Keep Button A released while the board starts. The profile has no light or console message to show that startup has finished. The firmware waits a scripted 3 seconds after reset before its loop runs, and a button already held at that moment does not open pairing. So wait about 5 seconds after the port reappears (scripted figure plus margin; not timed on a board). Then tap and release Button A, and run the pair command within the scripted 60-second window.

<!-- nm:run owner source=examples/bench-sessions/snippets/pair-enviro-plus.sh -->
<!-- include: examples/bench-sessions/snippets/pair-enviro-plus.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" enviro-plus "$BENCH_HOME/bundle" "$BENCH_PORT"
```

On success it prints one line, `real paired urn:nm:thing:<id>`. Record the id. Errors start with `bench route: `. Each `BENCH_HOME` allows one pairing attempt; "What can go wrong" says what to do after a failure.

Read once. The block prints JSON with three top-level keys: `evidence`, which must say `"real"`; `description`, whose `thing.actions` must be `{}`; and `snapshot`. Each room fact is an entry in `snapshot.facts`, with `value`, `unit`, `state`, `observed` and `producer`. The journal cursor is `snapshot.cursor`. Repeat the read if any fact is `unknown` with `why` `warming_up`. When all five are fresh, save the output. No sample of real output exists yet.

<!-- nm:run owner source=examples/bench-sessions/snippets/read.sh -->
<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

Shade the light sensor with your hand and keep it there until the read block finishes printing; the block starts a gateway first, which takes a few seconds. Run the same read block again and save that output too. With the gateway closed, run the serial test. It should print a dot and `1 passed`. Treat a skip as a setup failure.

<!-- nm:run owner source=examples/bench-sessions/snippets/e2e-enviro-plus.sh -->
<!-- include: examples/bench-sessions/snippets/e2e-enviro-plus.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_enviro_monitor
```

Note the finish time. Keep the image file name and version, `fw`, the pairing line, both snapshots with their `snapshot.cursor` values, the serial test's result line and the elapsed time. Fill in the [results sheet](../../examples/bench-sessions/record.md): the shaded read goes in its "Stimulus or button change" row. Save the outputs and the sheet together in the one evidence folder the sheet names. Label every observed number real, with its unit.

## Verify

The pass mark, set before the run:

1. Unshaded: all five room facts are fresh and measured, each with its unit, and `"evidence"` is `"real"`.
2. Shaded: `illuminance` is fresh and lower than in the unshaded read.
3. The serial test passes once, and no output action appears at any point: `description.thing.actions` stays `{}` and nothing on the board lights or moves. (The commands themselves print text; that is expected.)

The check the agent cannot write: the owner's hand over the sensor. The fall in light must line up with the moment the owner shaded it.

The silent-sensor half of this recipe is simulated only. A real version needs a fault fixture that takes the light sensor off the bus safely, and that fixture is **not built yet**.

## What a good and a bad run look like

| | Light sensor silent |
|---|---|
| Good (simulated) | `illuminance unknown / no_response`, value null, `last_valid` 123.25 lx; the other four are read again and stay fresh, as step 1's last line reports |
| Bad (described; not observed in any run) | `illuminance` stays `fresh` at its old value after the sensor stops answering. The fault is hidden. **Unplug USB and stop**, and record what you saw |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| `Enviro+ imports OK` does not print, with an `ImportError` | The board runs the plain RP2 image, not the vendor build | Back up the board, install the Pimoroni image as in step 3, then check again |
| `Enviro+ imports OK` does not print, with a connection or busy-port error | The port, the cable or the console, not the image | Do not install an image. Fix the port, or recover the console as in step 3, and check again |
| "the unit must be unpaired, in its local window and match the approved bundle" | The window closed, the board was paired before, or the installed files differ from the bundle | See the [parts recipe](parts-to-paired-device.md#what-can-go-wrong): a new `BENCH_HOME` alone does not unpair a board or fix a bad install |
| Facts stay `unknown` with `why` `warming_up` | The gas sensor is still settling | Wait, then read again; stop if they never settle |
| Shading does not lower `illuminance` | The light sensor is not the one being read, or the header is offset | **Stop: unplug USB.** Recheck the seating unpowered |
| The header is offset, or the board warms | Wrong orientation or a short | **Stop: unplug USB** |
| An output action appears | Wrong profile or board | **Stop: unplug USB** |
| The serial test is skipped | The port or link-key variable is not set | Treat as a setup failure; set both and rerun |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, who ran it, and both snapshots, each number labelled real with its unit. It links the public-safe record under `examples/bench-sessions/records/`.

## What this does not show

- **A real silent sensor.** The `no_response` case runs in the simulator only, until a fault fixture exists.
- **Accuracy.** No reading is compared with a reference instrument. Gas resistance is the sensor's raw reading, not an air-quality score.
- **A watch or a wake.** Nothing here alerts the agent; see [Watch a plant](../guides/watch-a-plant.md) for that.
- **Any hardware result.** Pins, addresses and the image's modules are scripted until an owner has run the bench steps.
- **Getting the console back.** The recovery steps the page links are unverified on hardware.

## Next

- [Sample: Read the room with Pico Enviro+](../../examples/pico/enviro-monitor/README.md)
- [Bench card 01](../../examples/bench-sessions/01-pico-enviro-read.md)
- [Recipe: Catch an unplugged soil probe and recover it](soil-unplug.md)
- [Reference: nm_observe](../reference/tools/nm_observe.md)

[All pages](../llms.txt)
