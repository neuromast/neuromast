# Pico RGB keypad status board

Read the pads on a Pimoroni Pico RGB Keypad Base and show a fixed status on its lights.

## What it shows

The scripted profile reports sixteen measured boolean facts, from `button_00` through
`button_15`. The simulated `ready` pattern lights pads 0 and 1. The simulated `check`
pattern lights pads 4 and 5. The scripted stop is pad 15. The labels follow expander bit
and LED chain order. Verify both maps on the actual base. A failed expander read returns
`unknown / no_response` for every pad and latches the stop.

## Parts and wiring

Use a headered RP2040 Pico, a Pimoroni Pico RGB Keypad Base and a USB data cable.
The candidate rig uses a separate momentary owner button and a latching series stop
with a second pole for sensing. Use an interposer that separates the Pico's VBUS
from the keypad base's VBUS. It needs a normally-off load switch with discharge,
an external pull-down on enable and powered-off isolation on all SPI lines.
Keep the expander on its separate logic supply so it can read the stop pad while
the lights are dark. The candidate rows and electrical levels are scripted.
[Wiring record](wiring.json) · [Pimoroni schematic and driver links](https://shop.pimoroni.com/products/pico-rgb-keypad-base#features)

| Pin | Scripted connection |
| --- | --- |
| GP4 / GP5 | TCA9555 data and clock. The driver sets every line to input and reads two active-low bytes at address `0x20`. |
| GP10 | Separate active-high button for pairing, latch reset and confirmation. |
| GP15 | Enable for the LED load switch and SPI isolation. Use a pull-down at the gate. |
| GP16 | Normally closed stop-sense pole to the Pico logic rail. |
| GP17 / GP18 / GP19 | APA102 bus select, clock and data. Isolate these lines when the light rail is off. |
| 3V3 / GND | Expander supply and common ground. |
| VBUS | Series stop and load switch feed the base's light rail from the sole USB supply. |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-keypad-status-board-dark.svg">
  <img src="../../../docs/figures/wiring-pico-keypad-status-board-light.svg" alt="Series contact A cuts the keypad's light rail without firmware. Candidate Pico wiring uses GP4 / GP5, GP10, GP15, GP16, GP17 / GP18 / GP19, 3V3 / GND and VBUS. GP15 enables the SPI isolator and the light rail's load switch. Its pull-down defaults both to off. The expander has separate supply and return conductors. Stop contact A is in series with the keypad base's light-rail supply, the only part that does not depend on firmware; stop contact B, a separate pole of the same latching stop, only tells the firmware to latch." width="720">
</picture>

## Safety

- **Local stop.** The device scans pad 15 locally. Pressing it latches the firmware and drops the light gate with no USB or network session. The separate series contact cuts LED power independently of firmware. Pad release leaves the latch set. Boot also starts latched.
- **Agent or provider loss.** The device schedules its own cutoff before enabling light. Silence from the agent, its provider or USB leaves the current pattern until that deadline. The device offers no renewal. The client simulates separate agent and USB loss. Provider liveness and physical cutoff timing await a bench witness.
- **Device limits.** Only the fixed patterns can light. Scripted maximum APA102 brightness code is 2 of 31 and the green channel is capped at 24 of 255. A scripted request can last 100 to 500 ms. The device allows 1,000 ms per device-clock minute and requires a scripted 100 ms gap for rail discharge. The hard timer cuts the gate. The firmware tests send signed over-limit requests and inject bus faults.
- **Local approval.** At the board, one press resets the latch and a separate press confirms one signed show request. Agent-written routines require exact-digest approval through the local authority console. The shared routine path has separate scripted tests. [Routine approval tests](../../../tests/gateway/test_routines.py)

## Run simulated

From `src/`, run `uv run python examples/pico/keypad-status-board/client.py`.
The client reads all pad facts through MCP and exercises local confirmation,
device refusal, agent and USB loss, and an offline stop.

<!-- include: examples/pico/keypad-status-board/output.txt -->
```text
simulated 16 button facts | button_03 and button_12 pressed
simulated light request refused before local confirmation
simulated device refuses a duration over 500 ms
simulated ready lights pads 0 and 1 after local confirmation
simulated agent disconnected | all lights dark at device deadline
simulated USB disconnected | all lights dark at device deadline
simulated stop pad pressed offline | all lights dark | release leaves latch set
```

Simulated serial discovery, authentication, description and reads pass on the scripted route.
The MicroPython Unix port imports the bundle and replays the shared reference vectors.
[Scripted route result](conformance.json)

## Install in the owner session

**Not run.** Confirm a MicroPython v1.29 RP2 image and the recovery path. From `src/`,
set `PICO_PORT` to the verified port and run `sh examples/pico/keypad-status-board/prepare.sh`.
This builds a bundle and prints the following scripted commands for review.

<!-- include: examples/pico/keypad-status-board/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

## Bench session

This sample has no separate bench card. Use the worksheet below.

## First bench session

| Record | Owner check |
| --- | --- |
| Photos and part revisions | Photograph both labels, the Pico headers, both rails and the two stop poles. Record the image and bundle digest. |
| Meter before power | Hold the series stop open. Confirm the VBUS break, gate pull-down and SPI isolation. Confirm the GPIO and ground mapping. |
| Pair for reads | Keep the light rail disconnected for first power. Press and release the owner button after boot. Obtain the paired read-only session and run the [Pico keypad E2E check](../../../e2e/README.md). |
| Check the pad map | Read the idle values. Press each pad separately and record the one fact that goes true. Identify and label the stop pad. |
| Separate output witness | With owner authorization and reviewed signing, confirm the gate stays off at boot. Measure rail rise and discharge and check LED indexing at the fixed cap. Rehearse over-limit refusal, loss and the offline stop. |
| Stop | Open the series stop and unplug USB if there is light at boot, wrong mapping, power on the isolated rail, an unexpected restart, or any light after cutoff. |

For the read-only pairing step, create a private directory with `BENCH_HOME="$(mktemp -d)"`.
Set `BUNDLE` to the reviewed bundle printed by the preparation script. With the light
rail disconnected, run `uv run python examples/bench-sessions/bench_route.py pair "$BENCH_HOME" keypad-status-board "$BUNDLE" "$PICO_PORT"`.
Use `"$BENCH_HOME/link.hex"` as `PICO_LINK_KEY_FILE` and the confirmed port as
`NEUROMAST_E2E_PICO`. The paired gateway exposes only read scopes for this session.

The wiring, interposer, expander and LED driver remain unverified on a board.
[Neuromast documentation index](../../../docs/llms.txt).
