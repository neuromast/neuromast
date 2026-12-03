# Run your first simulated ESP32

Read a simulated ESP32-C3 sensor, then check the button, pulse limits and stop on a simulated LED rig.

**Status.** Simulated ESP32 firmware and peripherals. Each client closes its temporary session when it exits.

From a shell, open `src/`, the folder with `pyproject.toml`. Install uv and Python 3.11 or later, the scripted minimum. Run `uv sync --locked`. The first sync may download dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

## Read the chip and door contact

Run `uv run python examples/esp32/room-sensor/client.py`. Read the chip's die temperature and the reed switch state through MCP, the protocol the client uses to read gateway facts. The scripted fault retains the last closed state as history. The checked transcript masks the changing age and device ID.

<!-- include: examples/esp32/room-sensor/output.txt -->
```text
simulated chip temperature: 34.5 Cel, age <masked>, from <thing>/temperature
simulated door contact: open, age <masked>, from <thing>/contact
simulated door contact: closed
simulated door contact: unknown (no_response), last closed state retained
```

The temperature comes from the chip itself. The reed switch is a separate input in the scripted wiring. An open switch or a detached lead reads `open`. The sample injects a read failure to produce `no_response`. Check the producer and device health when that reason appears. [Recover a reading](../guides/recover-from-a-lost-link.md#a-sensor-reading-went-unknown)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-esp32-room-sensor-dark.svg">
  <img src="../figures/wiring-esp32-room-sensor-light.svg" alt="The external reed contact is the only part you wire to the room sensor: candidate wiring for the esp32/room-sensor sample, a schematic of the ESP32-C3 development board's 3 used pins (GPIO4, GPIO9 and USB) and their parts." width="720">
</picture>

## Check the LED stop

Run `uv run python examples/esp32/c3-button-led/client.py`. The client reads the button, clears the boot latch and checks for refusal without a separate confirmation. It checks the scripted cap at the gateway and device before requesting an owner-confirmed pulse.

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

- **Local stop.** Pole A breaks the LED current path in the scripted circuit. Pole B tells firmware to latch. Reclosing the contacts leaves the latch set.
- **Agent or provider loss.** A started pulse has a device deadline and no renewal. The client advances the simulated clock without agent calls, then checks serial loss separately.
- **Device limits.** The firmware enforces the scripted 500 ms cap. The gateway can also refuse the same overlong request before it reaches the device.
- **Owner approval.** A separate local press confirms a pulse. An agent-written routine requires approval of its exact digest at the local console. [Approve a routine](../guides/approve-a-routine.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-esp32-c3-button-led-dark.svg">
  <img src="../figures/wiring-esp32-c3-button-led-light.svg" alt="Pole A cuts the LED current without firmware; pole B tells the firmware to latch: candidate wiring for the esp32/c3-button-led sample, a schematic of the ESP32-C3 development board's 5 used pins (GPIO3, GPIO10, GPIO1, GND and USB) and their parts. Stop pole A is in series with the LED current, the only part that does not depend on firmware; stop pole B, on the same latching stop, only tells the firmware to latch." width="720">
</picture>

## What differs from the Pico

<!-- include-table: firmware/esp32/README.md -->
API and pin facts in this table are documented by the vendors. The profile settings are scripted.

| Area | Pico (RP2040) | ESP32-C3 | Sources |
| --- | --- | --- | --- |
| USB route | Native USB CDC carries the MicroPython console. | Native USB Serial/JTAG exposes a fixed CDC/ACM serial function. Some boards use a USB-to-UART0 bridge. The entry point uses the image's binary console streams for either. Use one host connection at a time. | [Pico image](https://micropython.org/download/RPI_PICO/), [C3 image](https://micropython.org/download/ESP32_GENERIC_C3/), [C3 UART console setting](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/boards/ESP32_GENERIC_C3/mpconfigboard.h) |
| Timer type | The port's software timer can run a callback in hard interrupt context. | A hardware timer schedules a soft callback on the MicroPython VM. Specifying a hard callback raises an error. | [RP2 timers](https://docs.micropython.org/en/v1.29.0/rp2/quickref.html#timers), [ESP32 timers](https://docs.micropython.org/en/v1.29.0/esp32/quickref.html#timers), [ESP32 timer implementation](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/machine_timer.c) |
| Watchdog | The Pico binding uses the RP2040 watchdog to reset the board when feeding stops. | The MicroPython binding registers a user of the ESP-IDF hardware-backed task watchdog and requests panic handling on expiry. The board image controls the panic and reboot behavior. | [MicroPython WDT](https://docs.micropython.org/en/v1.29.0/library/machine.WDT.html), [ESP32 watchdog implementation](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/machine_wdt.c), [ESP-IDF watchdogs](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-reference/system/wdts.html) |
| Strapping pins | The Pico uses the board's BOOTSEL button to enter its UF2 loader. | C3 GPIO8 and GPIO9 affect boot. Keep GPIO9 high for normal flash boot. With GPIO8 high and GPIO9 low at reset, the ROM can enter joint download mode. GPIO2 should be high at boot per Espressif. GPIO8 can also affect ROM print routing according to eFuse settings. | [Pico BOOTSEL](https://micropython.org/download/RPI_PICO/), [C3 datasheet §3](https://documentation.espressif.com/esp32-c3_datasheet_en.pdf) |
| MicroPython image needed | Use the RP2 image for the board. Pico Enviro+ uses the vendor image for its drivers. | Use the v1.29 build for the exact C3 board and an accessible console. The upstream `ESP32_GENERIC_C3` build targets compatible C3 hardware. CyberBrick also needs `neopixel` and the stock GPIO8/9 wiring. Its shipped image and boot launcher need a separate owner review. | [Pico image](https://micropython.org/download/RPI_PICO/), [C3 image](https://micropython.org/download/ESP32_GENERIC_C3/), [NeoPixel API](https://docs.micropython.org/en/v1.29.0/library/neopixel.html), [CyberBrick quick reference](https://github.com/CyberBrick-Official/CyberBrick_Controller_Core/blob/9712a8439f339a09e454baf543b8e97a5b1f03a7/docs/cyberbrick_core/quickref.rst) |

The C3 timer callback waits for the MicroPython virtual machine. A stalled VM can delay software cutoff and stop sensing. The watchdog requests recovery after feeding stops. Physical recovery timing awaits measurement. Use the series contact as the firmware-independent stop and keep it open until drive is low and the latch is set. [ESP32 firmware cutoff](../../firmware/esp32/README.md#output-cutoff)

## Explore the CyberBrick core

The optional [CyberBrick sample](../../examples/esp32/cyberbrick-core/README.md) pulses an onboard pixel in simulation. Its scripted deadline and limits run in firmware. The sample describes local confirmation and the console approval required for routines. The physical stop breaks the sole USB power path on the bare core. The onboard button latches the firmware.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/wiring-esp32-cyberbrick-core-dark.svg">
  <img src="../figures/wiring-esp32-cyberbrick-core-light.svg" alt="Interrupt the sole USB supply to cut all power to the bare core: candidate wiring for the esp32/cyberbrick-core sample, a schematic of the CyberBrick core (ESP32-C3)'s 4 used pins (GPIO8, GPIO9, USB-C VBUS and VBAT) and their parts. A latching series contact in the sole USB supply is the only part that does not depend on firmware; the onboard button is a firmware stop that latches, and VBAT stays disconnected." width="720">
</picture>

## When you have a real board

Use the owner's [room sensor card](../../examples/bench-sessions/02-esp32-room-sensor.md) first. Use the [C3 button card](../../examples/bench-sessions/05-esp32-c3-button-led.md) with the LED detached. The wiring figures are scripted candidates and await checks on the actual board. An agent never flashes a board.

[Docs home](../index.md) · [All samples](../samples.md) · [All pages](../llms.txt)
