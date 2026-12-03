# ESP32-C3 room sensor

Read die temperature and a door or window reed contact on an ESP32-C3.

## What it shows

The `temperature` fact reports die temperature in Celsius. Use it as a chip reading.
The `contact` fact reports `open` with the magnet away and `closed` with the magnet near.
A GPIO read error returns `unknown / no_response` and retains the last valid state.
A disconnected contact lead reads open because the internal pull-up holds the input high.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-esp32-room-sensor-dark.svg">
  <img src="../../../docs/figures/wiring-esp32-room-sensor-light.svg" alt="The external reed contact is the only part you wire to the room sensor: candidate wiring for the esp32/room-sensor sample, a schematic of the ESP32-C3 development board's 3 used pins (GPIO4, GPIO9 and USB) and their parts." width="720">
</picture>

*The external reed contact is the only part you wire to the room sensor. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use a C3 development board with a BOOT button, a USB data cable and a normally open dry reed switch with its magnet. The wiring below is scripted and unverified. [Wiring record](wiring.json)

| Pin | Scripted connection |
| --- | --- |
| Internal temperature sensor | Read via MicroPython `esp32.mcu_temperature()`. |
| GPIO4 | Reed contact to GND with the internal pull-up. Confirm the pin is free on the selected board. |
| GPIO9 | Board BOOT button for pairing after boot. Release it for startup. |
| USB | Host data and power via the board's console. |

## Safety

- **Local stop.** This profile cannot act. It has no output to stop.
- **Agent or provider loss.** This profile cannot act. A missed reading ages out of the gateway.
- **Device limits.** This profile cannot act. Sample failures return `unknown` with a reason.
- **Local approval.** This profile cannot act. The exercise runs no agent-written routine.

## Run simulated

From `src/`, run `uv run python examples/esp32/room-sensor/client.py`. The client asserts value, unit, age and source. It masks the instance ID and age in the output.
On the simulated serial diagnostics, discovery, session, description and both reads passed.

<!-- include: examples/esp32/room-sensor/output.txt -->
```text
simulated chip temperature: 34.5 Cel, age <masked>, from <thing>/temperature
simulated door contact: open, age <masked>, from <thing>/contact
simulated door contact: closed
simulated door contact: unknown (no_response), last closed state retained
```

## Install in the owner session

**Not run.** Confirm an appropriate MicroPython v1.29 C3 image and set `PORT` to the confirmed console. Build with `uv run python -m firmware.esp32.deploy room-sensor /tmp/nm-room-sensor --port "$PORT"`.
The printed steps are `mpremote connect "$PORT" fs cp -r /tmp/nm-room-sensor/firmware /tmp/nm-room-sensor/neuromast :/`, `mpremote connect "$PORT" fs cp /tmp/nm-room-sensor/manifest.json /tmp/nm-room-sensor/esp32-build.json :/`, `mpremote connect "$PORT" fs cp /tmp/nm-room-sensor/main.py :/main.py` and `mpremote connect "$PORT" reset`.
Review [image, recovery and read checks](../../../firmware/esp32/README.md) first.

## Bench session

Use the [owner bench card](../../bench-sessions/02-esp32-room-sensor.md).

## First bench session

| Record | Owner check |
| --- | --- |
| Board photo and pins | Photograph the board label, pin legend, GPIO4 and GND leads, and reed magnet placement. Record the MicroPython image. |
| Pair and read | Boot with GPIO9 released. Press and release BOOT after startup to open pairing. Run the paired read check. |
| Move the magnet | Read with the magnet away, then near, then away. Expect open, closed and open. Record die temperature, state, time and producer. |
| End the session | Unplug USB if the board enters the loader, the expected facts are absent, or an output action appears. Record the image and the observed failure. |

The GPIO mapping, reed polarity, native die reading and console behavior await bench verification.

[Neuromast documentation index](../../../docs/llms.txt).
