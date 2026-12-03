# Watch a PicoBricks soil probe

Replay and arm a measured-input soil watch, then detect an unplugged probe.

## What it shows

The agent proposes an objective and a trigger on raw ADC counts. It replays
history before arming the trigger through the owner-registered poll route.
MCP returns one simulated wake. The next simulated dry episode collapses against the same scripted allowance. Pulling the scripted probe returns
`unknown / open_circuit` and preserves its last valid count.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-soil-watch-dark.svg">
  <img src="../../../docs/figures/wiring-pico-soil-watch-light.svg" alt="The soil signal's pull-down stays on the Pico side of the probe connector: candidate wiring for the pico/soil-watch sample, a schematic of the Raspberry Pi Pico's 4 used pins (GP28, GP10, 3V3 OUT and GND) and their parts." width="720">
</picture>

*The soil signal's pull-down stays on the Pico side of the probe connector. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use the PicoBricks soil probe and a Pico or PicoBricks carrier, a USB data
cable and a board-side pull-down. Choose the pull-down by measuring the
probe. The default pin below is a scripted candidate.

| Candidate pin | Connection | Direction and voltage |
| --- | --- | --- |
| Scripted GP28 | Probe signal with pull-down to ground at the Pico side | ADC input, scripted 0 to 3.3 V |
| Scripted GP10 | Active-high carrier or local button | Input, scripted 3.3 V |
| Scripted 3V3 OUT | Probe supply when the probe supports this voltage | Power, scripted 3.3 V |
| GND | Probe and pull-down return | Ground, scripted 0 V |

Find the actual connector on your carrier. Different revisions wire the ADC
differently. See [wiring data](wiring.json) and the
[photographed-pin worksheet](../../../docs/showcases/plant-bookcase/photographed-pins.md).

## Safety

- **Local stop without a network.** This read-only profile has no output to stop.
- **Agent or provider loss.** There is no output to return to a safe state.
- **Device-enforced limits.** The manifest exports no action and firmware initializes no output.
- **Local approval of an agent-written routine.** No routine can act on this profile.

`tests/samples/test_pico_projects.py::test_pico_mcp_sample` checks the read-only
run. `tests/firmware/test_showcase.py::test_plant_reads_pair_without_actuation_and_recover_an_open_probe`
checks read-only enforcement for the reduced probe profile.

## Run in simulation

From `src/`, run `uv sync --locked` to install the locked environment. Then run
`uv run python examples/pico/soil-watch/client.py`. You can run it without a Pico.

The client asserts its result. The gateway talks to the Pico firmware over
authenticated serial frames on scripted pins. The output omits generated IDs and timestamps.

<!-- include: examples/pico/soil-watch/output.txt -->
```text
simulated objective proposed
simulated replay passed with no excess wakes
simulated rule armed | objective active
simulated wake budget 1/hour and 1/day | 1 wake, 1 collapsed
simulated soil_raw unknown / open_circuit | last 27000
```

The MicroPython Unix check imports the bundle and replays the simulated serial
vectors with its copy of the node core. The simulated CLI route checks passed
for discovery, session, description and read. The route check skips full
vector replay, which is covered separately. See [the route result](conformance.json).
Repeat it with `uv run python -m examples.pico.check_route picobricks-read-reduced`.

## Prepare for the owner session

The print-only script creates a local bundle and opens no serial port. Set
`PICO_PORT` to the serial path you verified. Set `SOIL_ADC_GPIO` to the verified GPIO and `SOIL_OPEN_MAX` to the measured upper end of the unplugged band. Keep the scripted threshold in the simulator.
Run `sh examples/pico/soil-watch/prepare.sh` from `src/`.

<!-- include: examples/pico/soil-watch/prepare.sh -->
```sh
#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
: "${SOIL_ADC_GPIO:?Set SOIL_ADC_GPIO to the verified ADC GPIO}"
: "${SOIL_OPEN_MAX:?Set SOIL_OPEN_MAX to the measured open-band ceiling}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy picobricks-read-reduced "$scratch/bundle" --port "$PICO_PORT" \
  --soil-pin "$SOIL_ADC_GPIO" --soil-open-max "$SOIL_OPEN_MAX"
```

The script prints commands like these with your actual port and bundle paths.
The commands below are scripted examples. Hardware install and reset were not run.

<!-- include: examples/pico/soil-watch/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

## Optional status screen on the board

**Scripted, never run on a panel.** Add `--status-oled` to the deploy line to have
the firmware show its own state on the carrier's OLED. The manifest stays the same
and exports no display. Leave it off for the first session. Rebuild with it once
the plain read has passed. The screen is advisory, never a safety indicator. A scripted
frame with the probe unplugged, after one refused pairing attempt:

<!-- include: examples/pico/soil-watch/screen.txt -->
```text
PAIRED         \
ses live 0:03:40
soil    97 OPEN
btn     up FRESH



rf denied
```

Row 1 shows pairing and counts the window down after a press. Row 2 shows the session and the
uptime. The spinner and the clock move once a second, so a still screen means a
hung loop: the panel keeps its last image. The soil row shows the raw count and
`FRESH`, `STALE`, `UNKN` or `OPEN`. The last row shows the latest refusal. See
[the firmware notes](../../../firmware/pico/README.md#local-status-screen-opt-in).

## Bench session

Use the [owner bench card](../../bench-sessions/03-pico-soil-unplug.md).

## First bench session

- **Photograph.** Record the carrier revision, probe label and both ends of the leads.
- **Confirm.** Trace signal, supply and return. Verify the selected ADC pin is separate from any onboard sensor and the probe voltage stays within the Pico ADC range.
- **Press.** Tap the local button to open the pairing window after installing the reviewed read-only bundle. Keep pump and relay loads disconnected.
- **Expect.** Read fresh counts in a dry and a drained-moist reference. Unplug the signal and confirm `open_circuit` and the last valid count. Reconnect and check recovery. With the optional screen, the soil row should read `OPEN` with the unplugged raw count, then `FRESH` again (scripted).
- **Stop.** Power down if voltage exceeds the ADC range. If connected and unplugged bands overlap, postpone fault detection until you can sense connector presence.

The pin, unplugged band, calibration and dry threshold remain unverified.
The simulated raw counts are fixture data. Set a site threshold from your own
references before using the watch on a plant.

Record the board revision, photo IDs, pin check and observed result here.

- Revision and photos ______
- Pin and voltage checks ______
- Result and reason to stop, if any ______

For the opt-in serial read, set `NEUROMAST_E2E_PICO` to the verified port and
`PICO_LINK_KEY_FILE` to the paired node's private link-key file. From `src/`, run
`uv run pytest -q --board pico e2e/test_pico_samples.py -k soil_watch`.
This authenticates and reads the board.

## Used by

- Recipe: [Turn a bag of parts into a paired, read-only device](../../../docs/recipes/parts-to-paired-device.md)
- Recipe: [Catch an unplugged soil probe and recover it](../../../docs/recipes/soil-unplug.md)

[All pages](../../../docs/llms.txt)
