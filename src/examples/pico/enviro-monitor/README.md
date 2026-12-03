# Read the room with Pico Enviro+

Read room conditions and see a sensor fault come through as unknown.

## What it shows

MCP returns temperature, humidity, pressure, gas resistance and light.
Each measured fact carries a unit, timestamp and producer. The client computes
its age. Pulling the scripted light sensor off the bus returns `no_response`.
Gas resistance is the sensor's reading. Leave conversion to an air-quality
score out of the sample.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-enviro-monitor-dark.svg">
  <img src="../../../docs/figures/wiring-pico-enviro-monitor-light.svg" alt="The Enviro+ plugs straight onto the Pico header: five pins, no outputs: candidate wiring for the pico/enviro-monitor sample, a schematic of the Raspberry Pi Pico's 5 used pins (GP4, GP5, GP12, 3V3 OUT and GND) and their parts." width="720">
</picture>

*The Enviro+ plugs straight onto the Pico header: five pins, no outputs. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use a Pimoroni Pico Enviro+ with its built-in sensors, a compatible Pico
with the right header orientation, and a USB data cable. Seat the boards
directly together. The table shows scripted pin candidates.

| Candidate pin | Connection | Direction and voltage |
| --- | --- | --- |
| Scripted GP4 | SDA to the room sensors | Bidirectional, scripted 3.3 V |
| Scripted GP5 | SCL to the room sensors | Bidirectional, scripted 3.3 V |
| Scripted GP12 | Button A closes to ground | Active-low input, scripted 3.3 V |
| Scripted 3V3 OUT | Sensor supply at the header | Power, scripted 3.3 V |
| GND | Common return at the header | Ground, scripted 0 V |

Read the [Pimoroni example](https://github.com/pimoroni/pimoroni-pico/blob/main/micropython/examples/pico_enviro/enviro_all.py)
for driver expectations. The BME688 and LTR-559 identifiers are scripted matches.
See [wiring data](wiring.json).

## Safety

- **Local stop without a network.** This read-only profile has no output to stop.
- **Agent or provider loss.** There is no output to return to a safe state.
- **Device-enforced limits.** The manifest exports no action and firmware initializes no output.
- **Local approval of an agent-written routine.** No routine can act on this profile.

`tests/samples/test_pico_projects.py::test_pico_mcp_sample` checks the read-only
run. `tests/firmware/test_boards.py::test_enviro_reports_pimoroni_values_and_has_no_outputs`
checks facts and confirms that the profile initializes no output.

## Run in simulation

From `src/`, run `uv sync --locked` to install the locked environment. Then run
`uv run python examples/pico/enviro-monitor/client.py`. You can run it without a Pico.

The client asserts its result. The gateway talks to the Pico firmware over
authenticated serial frames on scripted pins. The expected output masks the thing ID and age.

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

The MicroPython Unix check imports the bundle and replays the simulated serial
vectors with its copy of the node core. The simulated CLI route checks passed
for discovery, session, description and read. The route check skips full
vector replay, which is covered separately. See [the route result](conformance.json).
Repeat it with `uv run python -m examples.pico.check_route enviro-plus`.

## Prepare for the owner session

The print-only script creates a local bundle and opens no serial port. Set
`PICO_PORT` to the serial path you verified. Start with the [Pimoroni MicroPython image instructions](https://github.com/pimoroni/pimoroni-pico/blob/main/setting-up-micropython.md). The image needs the board's I²C and sensor modules.
Run `sh examples/pico/enviro-monitor/prepare.sh` from `src/`.

<!-- include: examples/pico/enviro-monitor/prepare.sh -->
```sh
#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy enviro-plus "$scratch/bundle" --port "$PICO_PORT"
```

The script prints commands like these with your actual port and bundle paths.
The commands below are scripted examples. Hardware install and reset were not run.

<!-- include: examples/pico/enviro-monitor/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

## Bench session

Use the [owner bench card](../../bench-sessions/01-pico-enviro-read.md).

## First bench session

- **Photograph.** Record both boards, the header orientation and the revision marks.
- **Confirm.** Trace the scripted SDA, SCL, Button A, supply and return on the actual assembly.
- **Press.** Once the verified bundle boots, tap Button A to open the local pairing window.
- **Expect.** A paired board reports each room quantity. Cover the light sensor by hand and check that illuminance falls. Use a fault fixture for a real disconnected-sensor trial.
- **Stop.** Disconnect power if the header is offset, the board warms unexpectedly, or reads fail after settling. Check the driver image and bus before retrying.

Pin mapping, driver compatibility, warm-up and reference readings remain unverified.
Record the installed image and sensor readings in the owner's worksheet.

Record the board revision, photo IDs, pin check and observed result here.

- Revision and photos ______
- Pin and voltage checks ______
- Result and reason to stop, if any ______

For the opt-in serial read, set `NEUROMAST_E2E_PICO` to the verified port and
`PICO_LINK_KEY_FILE` to the paired node's private link-key file. From `src/`, run
`uv run pytest -q --board pico e2e/test_pico_samples.py -k enviro_monitor`.
This authenticates and reads the board.

## Used by

- Recipe: [Read the room sensors and catch one that stops answering](../../../docs/recipes/room-sensors.md)

[All pages](../../../docs/llms.txt)
