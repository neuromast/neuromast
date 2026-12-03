# Show a fixed PicoBricks room notice

Tell a person in the room to check the probe using a fixed OLED message.

## What it shows

The agent chooses `probe_out` from a firmware list. The board shows
“Check probe” after a local confirmation. The scripted display limit is
2,000 ms per notice, with at least a scripted 5,000 ms gap after each notice.
A hardware timer ends the display window without consulting MCP.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-oled-notice-dark.svg">
  <img src="../../../docs/figures/wiring-pico-oled-notice-light.svg" alt="One stop contact switches off the OLED's power and isolates its bus: candidate wiring for the pico/oled-notice sample, a schematic of the Raspberry Pi Pico's 7 used pins (GP4, GP5, GP10, GP15, GP16, 3V3 OUT and GND) and their parts. Stop contact A is in the enable path of the OLED's load switch and bus switch, the only part that does not depend on firmware; stop contact B, a separate pole of the same latching stop, only tells the firmware to latch." width="720">
</picture>

*One stop contact switches off the OLED's power and isolates its bus. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use a Pico or PicoBricks carrier, a detachable PicoBricks OLED, a USB data
cable, a momentary button, and a labelled latching stop with separate enable and sense
contacts. The scripted candidate module is the 0.96-inch SSD1306 display.
Use an active-high display load switch with discharge and a bus switch that
isolates both data lines when off. Choose compatible switches and I²C pull-ups
at the bench before connecting the display. Keep the sensor bus separate.

| Candidate pin | Connection | Direction and voltage |
| --- | --- | --- |
| Scripted GP4 | SDA to OLED through off-isolating bus switch | Bidirectional, scripted 3.3 V |
| Scripted GP5 | SCL to OLED through off-isolating bus switch | Bidirectional, scripted 3.3 V |
| Scripted GP15 | Switch enables through stop contact A, pulled low when open | Output, scripted 3.3 V |
| Scripted GP16 | Separate stop contact B to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted GP10 | Local momentary button to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted 3V3 OUT | Module supply through normally-off load switch | Power, scripted 3.3 V |
| GND | Pico, switch and module ground | Ground, scripted 0 V |

<!-- include: examples/pico/oled-notice/display-gate.txt -->
```text
Scripted candidate circuit
GP15 -> stop contact A (NC) -> active-high enable (pull-down) on both gates
3V3  -> load switch with discharge -> OLED VCC
GP4  <-> off-isolating bus switch <-> OLED SDA
GP5  <-> off-isolating bus switch <-> OLED SCL
3V3  -> stop contact B (NC) -> GP16 (pull-down)
3V3  -> momentary button (NO) -> GP10 (pull-down)
GND  -> common return
```

The hardware switch topology is a candidate. The scripted panel is 128 × 64
at address `0x3c`. Confirm the module and supply before wiring it. See the
[PicoBricks OLED example](https://picobricks.com/blogs/robotic-stem-projects/remote-test-project)
and [wiring data](wiring.json).

## Safety

- **Local stop without a network.** Contact A opens the switch enable path. Contact B informs the Pico, cuts its enable pin and latches the stop. A local reset requires a closed sense contact.
- **Agent or provider loss.** The display window ends on the device clock with the same cutoff when the agent or USB link drops. The output is blank when its isolated supply is off.
- **Device-enforced limits.** The node checks message tokens, duration and cumulative on-time. The OLED interlock enforces the scripted gap and the fixed text bounds. The driver never displays agent-supplied text.
- **Local approval of an agent-written routine.** The exact routine digest requires local console approval. This sample uses a scripted direct window and a separate local button press for each notice.

The simulation is `tests/samples/test_pico_projects.py::test_pico_mcp_sample`.
The routine test is
`tests/gateway/test_routines.py::test_mcp_runs_only_the_approved_installed_routine_bytes`.

## Run in simulation

From `src/`, run `uv sync --locked` to install the locked environment. Then run
`uv run python examples/pico/oled-notice/client.py`. You can run it without a Pico.

The client asserts its result. The gateway talks to the Pico firmware over
authenticated serial frames on scripted pins. The output omits generated IDs and timestamps.

<!-- include: examples/pico/oled-notice/output.txt -->
```text
simulated notice refused before local confirmation
simulated device refused free text and durations over 2000 ms
simulated OLED displays 'Check probe' for up to 1000 ms
simulated agent and USB lost | OLED blank at device deadline
simulated device refused another notice inside 5000 ms gap
simulated local stop opened offline | OLED blank | stop latched
```

The MicroPython Unix check imports the bundle and replays the simulated serial
vectors with its copy of the node core. The simulated CLI route checks passed
for discovery, session, description and read. The route check skips full
vector replay, which is covered separately. See [the route result](conformance.json).
Repeat it with `uv run python -m examples.pico.check_route oled-notice`.

## Prepare for the owner session

The print-only script creates a local bundle and opens no serial port. Set
`PICO_PORT` to the serial path you verified. Start with an owner-reviewed RP2 MicroPython image. The firmware drives the SSD1306 itself, one 128-byte page per write, so no display driver is installed: a whole 1 KB frame in one write timed out on the owner's panel at 100 kHz (real, 27 Nov).
Run `sh examples/pico/oled-notice/prepare.sh` from `src/`.

<!-- include: examples/pico/oled-notice/prepare.sh -->
```sh
#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy oled-notice "$scratch/bundle" --port "$PICO_PORT"
```

The script prints commands like these with your actual port and bundle paths.
The commands below are scripted examples. Hardware install and reset were not run.

<!-- include: examples/pico/oled-notice/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

## Bench session

This sample has no separate bench card. Use the first bench session worksheet below.

## First bench session

- **Photograph.** Record the display connector, polarity marks, switches and stop contacts.
- **Confirm.** Meter the rail with the gate off and check that SDA and SCL cannot feed the display while isolated. Verify the address and both stop contacts. Leave other loads disconnected.
- **Press.** Pair locally, close the stop, and tap to reset. Wait for the boot budget inhibit to clear. Press again before asking for a signed notice.
- **Expect.** The message appears, then the screen goes blank by the signed cutoff. Watch for a blank screen when opening the stop during a notice with data disconnected. Check that the device stays latched after reclosing.
- **Stop.** Remove power if the screen lights at boot, stays visible after the gate opens or backfeeds through data. Finish the gate checks before connecting a module with hardwired power.

The driver, switch components, isolation, timings and readability remain
unverified on a board. Use the [owner safety checks](../../../e2e/README.md)
for the physical session. For the serial read check, keep the display
disconnected and the boot latch set.

Record the board revision, photo IDs, pin check and observed result here.

- Revision and photos ______
- Pin and voltage checks ______
- Result and reason to stop, if any ______

For the opt-in serial read, set `NEUROMAST_E2E_PICO` to the verified port and
`PICO_LINK_KEY_FILE` to the paired node's private link-key file. From `src/`, run
`uv run pytest -q --board pico e2e/test_pico_samples.py -k oled_notice`.
This authenticates and reads the board.

[All pages](../../../docs/llms.txt)
