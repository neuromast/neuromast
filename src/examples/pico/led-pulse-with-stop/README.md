# Pulse a Pico LED with a local stop

Pulse one low-current LED within a device limit and open its stop with the link down.

## What it shows

The owner resets the boot latch, then makes a separate confirmation press.
The MCP client requests a scripted 400 ms pulse. A signed command starts
it and the device's timer ends it. A scripted 900 ms dry request goes
directly to the device so the test can check the device's own refusal.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-led-pulse-with-stop-dark.svg">
  <img src="../../../docs/figures/wiring-pico-led-pulse-with-stop-light.svg" alt="Opening stop contact A breaks the LED current without firmware: candidate wiring for the pico/led-pulse-with-stop sample, a schematic of the Raspberry Pi Pico's 5 used pins (GP15, GP16, GP10, 3V3 OUT and GND) and their parts. Stop contact A is in series with the LED current, the only part that does not depend on firmware; stop contact B, a separate pole of the same latching stop, only tells the firmware to latch." width="720">
</picture>

*Opening stop contact A breaks the LED current without firmware. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/safety-four-dark.svg">
  <img src="../../../docs/figures/safety-four-light.svg" alt="The LED stop lives in the circuit, the limits in the Pico, approval at the console: on the Pico LED sample, stop contact A opens the LED current without firmware, the Pico ends each pulse on its own clock and enforces the owner's caps, and the owner approves a routine's digest at the console; the agent holds no key." width="720">
</picture>

*The four safety items on one acting sample, each under the part that enforces it. The limits are scripted values in the sample, so none is shown. Simulated only.*

Use a dedicated Pico, a low-current indicator LED, a series resistor, a
normally open momentary button, a labelled latching stop with separate load and sense
contacts, and a USB data cable. Select the resistor for the maximum possible
GPIO current even if the LED shorts. Check the stop's rating at that current.

| Candidate pin | Connection | Direction and voltage |
| --- | --- | --- |
| Scripted GP15 | Series resistor, LED, stop contact A, ground | Output, scripted 3.3 V |
| Scripted GP16 | Stop contact B to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted GP10 | Momentary button to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted 3V3 OUT | Logic supply for the button and stop sense | Power, scripted 3.3 V |
| GND | LED return via contact A and logic ground | Ground, scripted 0 V |

<!-- include: examples/pico/led-pulse-with-stop/series-stop.txt -->
```text
Scripted candidate circuit
GP15 -> current-limit resistor -> LED anode/cathode -> stop contact A (NC) -> GND
3V3  -> stop contact B (NC) -> GP16 (pull-down)
3V3  -> momentary button (NO) -> GP10 (pull-down)
```

Both stop contacts are normally closed. Contact A is in the LED current
path and is the only part of the stop circuit that works independently of
firmware. Contact B supplies the sense input. See [wiring data](wiring.json).

## Safety

- **Local stop without a network.** Opening the series contact cuts LED current. The separate sense contact trips an interrupt and latches the device. Reclosing the contacts leaves it latched until the owner resets it.
- **Agent or provider loss.** A pulse ends at its device deadline without renewal. The simulated agent disconnect and USB cut are separate checks. Provider-level liveness remains unverified.
- **Device-enforced limits.** The scripted cap is 500 ms per pulse. The firmware also limits cumulative on-time. The simulated device refuses an over-long request.
- **Local approval of an agent-written routine.** A routine requires local console approval of its exact digest before it runs. This sample uses a scripted direct window and a local press for each pulse. The reset press supplies no confirmation.

See `tests/samples/test_pico_projects.py::test_pico_mcp_sample` for the scripted
sequence and `tests/firmware/test_showcase.py::test_bench_refuses_over_limit_late_and_unconfirmed_requests`
for the authenticated live refusal. The routine test is
`tests/gateway/test_routines.py::test_mcp_runs_only_the_approved_installed_routine_bytes`.

## Run in simulation

From `src/`, run `uv sync --locked` to install the locked environment. Then run
`uv run python examples/pico/led-pulse-with-stop/client.py`. You can run it without a Pico.

The client asserts its result. The gateway talks to the Pico firmware over
authenticated serial frames on scripted pins. The output omits receipts and reports only scripted time bounds.

<!-- include: examples/pico/led-pulse-with-stop/output.txt -->
```text
simulated write refused before local confirmation
simulated device refused 900 ms | scripted cap 500 ms
simulated owner-confirmed pulse 400 ms | LED on
simulated series stop opened offline | LED off | stop latched
simulated agent session closed | LED off at device deadline
simulated USB link cut | LED off at device deadline
```

The MicroPython Unix check imports the bundle and replays the simulated serial
vectors with its copy of the node core. The simulated CLI route checks passed
for discovery, session, description and read. The route check skips full
vector replay, which is covered separately. See [the route result](conformance.json).
Repeat it with `uv run python -m examples.pico.check_route bench-led`.

## Prepare for the owner session

The print-only script creates a local bundle and opens no serial port. Set
`PICO_PORT` to the serial path you verified. Start from an owner-reviewed RP2 MicroPython installation with an accessible REPL.
Run `sh examples/pico/led-pulse-with-stop/prepare.sh` from `src/`.

<!-- include: examples/pico/led-pulse-with-stop/prepare.sh -->
```sh
#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy bench-led "$scratch/bundle" --port "$PICO_PORT"
```

The script prints commands like these with your actual port and bundle paths.
The commands below are scripted examples. Hardware install and reset were not run.

<!-- include: examples/pico/led-pulse-with-stop/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

## Bench session

Use the [owner bench card](../../bench-sessions/04-pico-led-pulse-with-stop.md).

## First bench session

- **Photograph.** Record the Pico, LED polarity, resistor marking and both stop contact pairs.
- **Confirm.** With power off, meter both stop contacts independently. Trace the LED's entire series path. Keep the pump, relay loads and water clear.
- **Press.** Pair locally using the bench card. Close the stop, then tap and release the button to reset. Wait for `budget_lost` to clear. Confirm a short pulse with a separate press and an owner-approved signing route.
- **Expect.** Check the actual light, then repeat while opening the stop with the data link down. Reclosing the switch leaves the LED off. Check loss of the agent and of USB data in separate trials with board power retained.
- **Stop.** Remove power if the light appears at boot, persists after opening the stop, or returns before a fresh confirmation. Keep the load disconnected until the cause is found.

Pin continuity, current, contact ratings, real pulse timing and the owner signing
route remain unverified. Follow the [dry LED bench card](../../../docs/showcases/plant-bookcase/dry-led-bench.md).
For the read-only serial check, leave the LED disconnected and begin with the
boot latch still set.

Record the board revision, photo IDs, pin check and observed result here.

- Revision and photos ______
- Pin and voltage checks ______
- Result and reason to stop, if any ______

For the opt-in serial read, set `NEUROMAST_E2E_PICO` to the verified port and
`PICO_LINK_KEY_FILE` to the paired node's private link-key file. From `src/`, run
`uv run pytest -q --board pico e2e/test_pico_samples.py -k led_pulse_with_stop`.
This authenticates and reads the board.

## Used by

- Recipe: [Press the stop and show the agent cannot clear it](../../../docs/recipes/press-the-stop.md)
- Recipe: [Lose the agent and score what the device does next](../../../docs/recipes/lose-the-agent.md)

[All pages](../../../docs/llms.txt)
