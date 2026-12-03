# CyberBrick core button and light

Read the onboard button and pulse the bare core's onboard light under a local stop latch.

## What it shows

The active-low button becomes a measured fact. The onboard pixel pulses green at a fixed, capped level. A press during a pulse cuts it in firmware and latches future requests. An idle tap also latches. A fresh hold and release clears the latch. A second hold and release authorizes one pulse.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-esp32-cyberbrick-core-dark.svg">
  <img src="../../../docs/figures/wiring-esp32-cyberbrick-core-light.svg" alt="Interrupt the sole USB supply to cut all power to the bare core: candidate wiring for the esp32/cyberbrick-core sample, a schematic of the CyberBrick core (ESP32-C3)'s 4 used pins (GPIO8, GPIO9, USB-C VBUS and VBAT) and their parts. A latching series contact in the sole USB supply is the only part that does not depend on firmware; the onboard button is a firmware stop that latches, and VBAT stays disconnected." width="720">
</picture>

*Interrupt the sole USB supply to cut all power to the bare core. Candidate wiring, unverified: check against a photograph of your board. Generated from wiring.json; pins and voltages are scripted and none has been checked on a board.*

Use the bare CyberBrick core, a USB data cable and an accessible latching series USB power contact for acting checks. Unplugging the sole USB supply also cuts power. Leave VBAT and all other supplies disconnected. Leave the receiver, motors, servos and attachments off the core. Moving parts wait for a supervised bench. The onboard pin facts come from the vendor. The wiring is unverified on this unit. [Vendor hardware reference](https://github.com/CyberBrick-Official/CyberBrick_Controller_Core/blob/9712a8439f339a09e454baf543b8e97a5b1f03a7/docs/cyberbrick_core/start/index.rst), [Wiring record](wiring.json).

| Pin | Scripted use |
| --- | --- |
| GPIO8 | Keep the onboard WS2812 data wiring. Do not add a load to this strap pin. |
| GPIO9 | Keep the stock active-low button. Release it during reset so the board can boot from flash. |
| USB-C VBUS | Sole supply. Use the latching series cutoff or unplug at the core. |
| VBAT | Leave disconnected. |

## Safety

- **Local stop.** The button latches in firmware with the network absent. The series supply contact is the only part of the stop that does not depend on firmware. A powered WS2812 can retain its last color across an MCU reset. [Cutoff details](../../../firmware/esp32/README.md#output-cutoff).
- **Agent or provider loss.** The local pulse ends when the board can service its deadline, regardless of agent or serial traffic. The watchdog attempts recovery if the loop stalls. A stalled board can need the power contact to go dark.
- **Device limits.** The scripted green code is 12 of 255. The other channels stay zero. The scripted time cap is 500 ms and the scripted tally is 5% per minute. The firmware accepts a duration only.
- **Local approval.** Hold and release for at least a scripted one second to clear the latch. Repeat to confirm one pulse within a scripted five-second window. The sample runs no agent-written routine. Such a routine needs its digest approved at the local owner console.

## Run simulated

From `src/`, run `uv run python examples/esp32/cyberbrick-core/client.py`.
The client asserts its reads, payload and stop behavior with the real gateway and MCP.
On the simulated serial diagnostics, discovery, session, description and button read passed.

<!-- include: examples/esp32/cyberbrick-core/output.txt -->
```text
simulated onboard button changed from released to pressed
simulated onboard light at scripted green code 12/255
simulated onboard light black at the pulse deadline
simulated onboard stop blacked the pixel and latched
```

## Install in the owner session

**Not run.** Back up the vendor app and verify how to restore it before choosing a MicroPython v1.29 C3 image with `neopixel`. Check the vendor boot launcher for startup conflicts. Keep peripherals and batteries disconnected. Set `PORT` to the confirmed console. Build with `uv run python -m firmware.esp32.deploy cyberbrick-core /tmp/nm-cyberbrick-core --port "$PORT"`.
The printed steps are `mpremote connect "$PORT" fs cp -r /tmp/nm-cyberbrick-core/firmware /tmp/nm-cyberbrick-core/neuromast :/`, `mpremote connect "$PORT" fs cp /tmp/nm-cyberbrick-core/manifest.json /tmp/nm-cyberbrick-core/esp32-build.json :/`, `mpremote connect "$PORT" fs cp /tmp/nm-cyberbrick-core/main.py :/main.py` and `mpremote connect "$PORT" reset`.
Review the image and recovery checks. A live pulse also needs an installed acting route and a local owner grant. [Firmware and read checks](../../../firmware/esp32/README.md).

## Bench session

This sample has no separate bench card. Use the first bench session worksheet below.

## First bench session

| Record | Owner check |
| --- | --- |
| Core photo and power | Photograph the board label, button, pixel, USB connector and empty attachment sockets. Confirm stock GPIO8 and GPIO9 in the vendor documentation. Check that opening the series contact removes all core power without back-feed. Unplug the core if it stays powered. |
| Boot and read | Leave the button released during startup. Verify the pixel goes black. Press and release to open pairing. Read the button over the paired link. |
| Test a short pulse | Clear the latch with a local hold and release. Wait for the reboot budget inhibit. Make a second hold and release and start a short pulse under the owner grant. Expect dim green followed by black. |
| Stop and recover | Press the button during a pulse with the USB power contact within reach. Verify the latch blocks another pulse. Operate the power contact and check that a new boot starts black and latched. |
| End the session | Cut USB power if the pixel stays lit, boot enters the loader, or the stock application starts. Record the failure and image before further attempts. |

The pixel format, observed brightness, time to black, recovery path and installed MicroPython image await bench verification on the owner's core.

[Neuromast documentation index](../../../docs/llms.txt).
