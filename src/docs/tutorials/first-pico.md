# Run your first simulated Pico

Read simulated room conditions, wake an agent from a soil reading and stop an owner-confirmed LED pulse.

**Status.** Simulated Pico firmware and peripherals. The clients use a fresh temporary session for each run and clean it up when they exit.

From a shell, open `src/`, the folder with `pyproject.toml`. Install uv and Python 3.11 or later, the scripted minimum. Run `uv sync --locked`. The first sync may download dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

## Read room conditions

Run `uv run python examples/pico/enviro-monitor/client.py`. The client uses the [Model Context Protocol (MCP)](../glossary.md#parts) to read facts through the gateway. Each reading includes a unit, its age and its producer. The last two lines come from a simulated light sensor fault: illuminance turns unknown, and the other four readings are read again and stay fresh. The checked transcript masks the changing age and device ID.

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

The Enviro+ sensors sit on the Pico header in this scripted wiring plan. This sample reads temperature, humidity, pressure, gas resistance and light. For a reading with `unknown / no_response`, check the producer and device health. [Recover a reading](../guides/recover-from-a-lost-link.md#a-sensor-reading-went-unknown)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-pico-enviro-monitor-dark.svg">
  <img src="../figures/wiring-pico-enviro-monitor-light.svg" alt="The Enviro+ plugs straight onto the Pico header: five pins, no outputs: candidate wiring for the pico/enviro-monitor sample, a schematic of the Raspberry Pi Pico's 5 used pins (GP4, GP5, GP12, 3V3 OUT and GND) and their parts." width="720">
</picture>

## Watch a soil reading

Run `uv run python examples/pico/soil-watch/client.py`. The client proposes an objective and a notification rule. It replays the rule against history, then arms the tested revision. The rule uses a measured input on an owner-registered route and sends summary evidence within the grant, the owner's record of permissions. A wake is a note that asks for the agent's attention.

<!-- include: examples/pico/soil-watch/output.txt -->
```text
simulated objective proposed
simulated replay passed with no excess wakes
simulated rule armed | objective active
simulated wake budget 1/hour and 1/day | 1 wake, 1 collapsed
simulated soil_raw unknown / open_circuit | last 27000
```

The simulated dry stretches produce one wake and one collapsed occurrence in the journal. Then the client simulates an unplug. `open_circuit` means the current value is unknown. The retained count is history. [Trace a wake](watch-and-wake.md) · [Arm a trigger](../guides/arm-a-trigger.md)

The scripted wiring places the pull-down on the board side of the probe connector. The simulated fault uses the resulting open-circuit band.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-pico-soil-watch-dark.svg">
  <img src="../figures/wiring-pico-soil-watch-light.svg" alt="The soil signal's pull-down stays on the Pico side of the probe connector: candidate wiring for the pico/soil-watch sample, a schematic of the Raspberry Pi Pico's 4 used pins (GP28, GP10, 3V3 OUT and GND) and their parts." width="720">
</picture>

## Stop an LED pulse with the link down

Run `uv run python examples/pico/led-pulse-with-stop/client.py`. The first simulated button press clears the boot latch. A separate press confirms a pulse. The device refuses the overlong dry check before any light comes on.

<!-- include: examples/pico/led-pulse-with-stop/output.txt -->
```text
simulated write refused before local confirmation
simulated device refused 900 ms | scripted cap 500 ms
simulated owner-confirmed pulse 400 ms | LED on
simulated series stop opened offline | LED off | stop latched
simulated agent session closed | LED off at device deadline
simulated USB link cut | LED off at device deadline
```

- **Local stop.** Opening contact A breaks the scripted LED circuit independently of firmware. Contact B tells firmware to latch. Closing the contacts again leaves the latch set until a local reset.
- **Agent or provider loss.** The device ends a pulse on its own clock without renewal. The sample checks agent-session loss and USB loss separately. Provider liveness awaits verification.
- **Device limits.** The firmware enforces the scripted 500 ms pulse cap and cumulative on-time.
- **Owner approval.** Each simulated pulse requires a local press. An agent-written routine also needs approval of its exact digest at the local console. [Approve a routine](../guides/approve-a-routine.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-pico-led-pulse-with-stop-dark.svg">
  <img src="../figures/wiring-pico-led-pulse-with-stop-light.svg" alt="Opening stop contact A breaks the LED current without firmware: candidate wiring for the pico/led-pulse-with-stop sample, a schematic of the Raspberry Pi Pico's 5 used pins (GP15, GP16, GP10, 3V3 OUT and GND) and their parts. Stop contact A is in series with the LED current, the only part that does not depend on firmware; stop contact B, a separate pole of the same latching stop, only tells the firmware to latch." width="720">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/safety-four-dark.svg">
  <img src="../figures/safety-four-light.svg" alt="The LED stop lives in the circuit, the limits in the Pico, approval at the console: on the Pico LED sample, stop contact A opens the LED current without firmware, the Pico ends each pulse on its own clock and enforces the owner's caps, and the owner approves a routine's digest at the console; the agent holds no key." width="720">
</picture>

## Explore a bounded display

The optional [OLED notice sample](../../examples/pico/oled-notice/README.md) uses fixed messages and a device cutoff. In the scripted circuit, stop contact A disables power and isolates the data bus. Contact B tells firmware to latch. The sample documents its loss behavior, owner confirmation and the console approval required for routines.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-pico-oled-notice-dark.svg">
  <img src="../figures/wiring-pico-oled-notice-light.svg" alt="One stop contact switches off the OLED's power and isolates its bus: candidate wiring for the pico/oled-notice sample, a schematic of the Raspberry Pi Pico's 7 used pins (GP4, GP5, GP10, GP15, GP16, 3V3 OUT and GND) and their parts. Stop contact A is in the enable path of the OLED's load switch and bus switch, the only part that does not depend on firmware; stop contact B, a separate pole of the same latching stop, only tells the firmware to latch." width="720">
</picture>

## When you have a real board

Use the owner's [Enviro+ read card](../../examples/bench-sessions/01-pico-enviro-read.md), then the [soil unplug card](../../examples/bench-sessions/03-pico-soil-unplug.md). Use the [series-stop LED card](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md) for an unloaded rehearsal. A pulse requires the card's separately authorized witness run. The wiring figures are scripted candidates and await checks on the actual board. An agent never flashes a board.

[Docs home](../index.md) · [All samples](../samples.md) · [All pages](../llms.txt)
