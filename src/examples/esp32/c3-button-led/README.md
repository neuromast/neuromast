# ESP32-C3 button and bench LED

Read a button and witness one owner-confirmed pulse with a physical stop.

## What it shows

The MCP client reads the button on a simulated C3. A local press confirms one signed pulse. The gateway and the device independently reject an overlong pulse. Opening the stop latches the output. Reclosing the contact alone leaves the latch set.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-esp32-c3-button-led-dark.svg">
  <img src="../../../docs/figures/wiring-esp32-c3-button-led-light.svg" alt="Pole A cuts the LED current without firmware; pole B tells the firmware to latch: candidate wiring for the esp32/c3-button-led sample, a schematic of the ESP32-C3 development board's 5 used pins (GPIO3, GPIO10, GPIO1, GND and USB) and their parts. Stop pole A is in series with the LED current, the only part that does not depend on firmware; stop pole B, on the same latching stop, only tells the firmware to latch." width="720">
</picture>

*Pole A cuts the LED current without firmware; pole B tells the firmware to latch. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use a plain ESP32-C3 development board, a USB data cable, a bench LED, a momentary button, resistors and a latching stop with two normally closed poles. The pin assignments and voltages below are scripted and await bench verification. [Wiring record](wiring.json).

| Pin | Scripted connection |
| --- | --- |
| GPIO3 | Button to ground. Firmware enables the internal pull-up. |
| GPIO10 | Through a 1 kΩ resistor and stop pole A to the LED anode. Add a 10 kΩ pull-down from the pin to ground. |
| GPIO1 | Stop pole B to ground. Firmware enables the internal pull-up. Open reads high. |
| GND | LED cathode, button return, stop sense return and pull-down. |
| USB | Host data and power. Use the verified Serial/JTAG or UART0 bridge connection. |

## Safety

- **Local stop.** Pole A breaks the LED circuit directly. It is the only part of the stop that does not depend on firmware. Pole B tells firmware to latch even with the network absent. Keep the contact open until the firmware reports the latch.
- **Agent or provider loss.** A pulse ends on the board's own clock when requests cease or serial is lost. It cannot be extended. With a stalled VM, the watchdog attempts recovery and the contact still cuts power. Physical timing remains unverified.
- **Device limits.** The scripted cap is 500 ms and the scripted tally is 5% per minute. The timer callback and loop enforce the deadline when the VM can run. [Cutoff details](../../../firmware/esp32/README.md#output-cutoff).
- **Local approval.** Reset the latch locally, then press and release the button again to approve one pulse. The scripted confirmation lasts five seconds. There is no agent-written routine in the sample. Such a routine needs its digest approved at the local owner console.

## Run simulated

From `src/`, run `uv run python examples/esp32/c3-button-led/client.py`.
The client asserts its output through the real gateway and MCP. The device preview uses an authenticated serial request.
On the simulated serial diagnostics, discovery, session, description and button read passed.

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

## Install in the owner session

**Not run.** With a MicroPython v1.29 C3 image and the stop open, set `PORT` to the confirmed console. Build with `uv run python -m firmware.esp32.deploy c3-button-led /tmp/nm-c3-button-led --port "$PORT"`.
The printed steps are `mpremote connect "$PORT" fs cp -r /tmp/nm-c3-button-led/firmware /tmp/nm-c3-button-led/neuromast :/`, `mpremote connect "$PORT" fs cp /tmp/nm-c3-button-led/manifest.json /tmp/nm-c3-button-led/esp32-build.json :/`, `mpremote connect "$PORT" fs cp /tmp/nm-c3-button-led/main.py :/main.py` and `mpremote connect "$PORT" reset`.
Review the image and recovery checks. A live pulse also needs an installed acting route and a local owner grant. [Firmware and read checks](../../../firmware/esp32/README.md).

## Bench session

Use the [owner bench card](../../bench-sessions/05-esp32-c3-button-led.md).

## First bench session

| Record | Owner check |
| --- | --- |
| Board photo and wiring | Photograph the board labels, both stop poles, LED polarity and resistors. Confirm the GPIO3, GPIO10 and GPIO1 map against the exact board. Check continuity on each stop pole with power off. |
| First power and pairing | Start with the stop open. Confirm the LED stays dark across boot. Press and release the button to open the local pairing window. Confirm the read shows released, then pressed. |
| Local reset and pulse | Close the stop. Press and release once to clear the latch. Wait for the reboot budget inhibit to clear. Press again and start a short pulse under an owner-issued grant. Record the receipt and observed dark state. |
| Stop and loss | Keep the stop in hand. Open it during a pulse and confirm the LED goes dark before checking software. Confirm a later pulse is refused after reclosure. Separately lose the agent and then the serial link during short pulses. Record the observed result for each. |
| End the session | Open the stop and cut USB power if the LED lights on boot, survives an open stop or restarts on reclosure. Record the failure before any further attempt. |

The pin map, boot levels, reset timing, loss timing and optical result are unverified on hardware.

[Neuromast documentation index](../../../docs/llms.txt).
