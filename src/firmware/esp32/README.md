# ESP32 firmware

The ESP32-C3 runs the shared Neuromast node over its MicroPython serial console.

**Simulated.** CPython uses scripted pins, a pixel, a timer, a watchdog and binary serial streams. No board was flashed or driven.

| Profile | Facts | Actions |
| --- | --- | --- |
| [c3-button-led](../../examples/esp32/c3-button-led/README.md) | External button | Owner-confirmed external LED pulse |
| [room-sensor](../../examples/esp32/room-sensor/README.md) | Die temperature and reed contact | Read-only |
| [cyberbrick-core](../../examples/esp32/cyberbrick-core/README.md) | Onboard button | Owner-confirmed onboard pixel pulse |

## Pico and ESP32: what differs

API and pin facts in this table are documented by the vendors. The profile settings are scripted.

| Area | Pico (RP2040) | ESP32-C3 | Sources |
| --- | --- | --- | --- |
| USB route | Native USB CDC carries the MicroPython console. | Native USB Serial/JTAG exposes a fixed CDC/ACM serial function. Some boards use a USB-to-UART0 bridge. The entry point uses the image's binary console streams for either. Use one host connection at a time. | [Pico image](https://micropython.org/download/RPI_PICO/), [C3 image](https://micropython.org/download/ESP32_GENERIC_C3/), [C3 UART console setting](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/boards/ESP32_GENERIC_C3/mpconfigboard.h) |
| Timer type | The port's software timer can run a callback in hard interrupt context. | A hardware timer schedules a soft callback on the MicroPython VM. Specifying a hard callback raises an error. | [RP2 timers](https://docs.micropython.org/en/v1.29.0/rp2/quickref.html#timers), [ESP32 timers](https://docs.micropython.org/en/v1.29.0/esp32/quickref.html#timers), [ESP32 timer implementation](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/machine_timer.c) |
| Watchdog | The Pico binding uses the RP2040 watchdog to reset the board when feeding stops. | The MicroPython binding registers a user of the ESP-IDF hardware-backed task watchdog and requests panic handling on expiry. The board image controls the panic and reboot behavior. | [MicroPython WDT](https://docs.micropython.org/en/v1.29.0/library/machine.WDT.html), [ESP32 watchdog implementation](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/machine_wdt.c), [ESP-IDF watchdogs](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-reference/system/wdts.html) |
| Strapping pins | The Pico uses the board's BOOTSEL button to enter its UF2 loader. | C3 GPIO8 and GPIO9 affect boot. Keep GPIO9 high for normal flash boot. With GPIO8 high and GPIO9 low at reset, the ROM can enter joint download mode. GPIO2 should be high at boot per Espressif. GPIO8 can also affect ROM print routing according to eFuse settings. | [Pico BOOTSEL](https://micropython.org/download/RPI_PICO/), [C3 datasheet §3](https://documentation.espressif.com/esp32-c3_datasheet_en.pdf) |
| MicroPython image needed | Use the RP2 image for the board. Pico Enviro+ uses the vendor image for its drivers. | Use the v1.29 build for the exact C3 board and an accessible console. The upstream `ESP32_GENERIC_C3` build targets compatible C3 hardware. CyberBrick also needs `neopixel` and the stock GPIO8/9 wiring. Its shipped image and boot launcher need a separate owner review. | [Pico image](https://micropython.org/download/RPI_PICO/), [C3 image](https://micropython.org/download/ESP32_GENERIC_C3/), [NeoPixel API](https://docs.micropython.org/en/v1.29.0/library/neopixel.html), [CyberBrick quick reference](https://github.com/CyberBrick-Official/CyberBrick_Controller_Core/blob/9712a8439f339a09e454baf543b8e97a5b1f03a7/docs/cyberbrick_core/quickref.rst) |

## Output cutoff

The shared node enforces the scripted 500 ms pulse cap, matches the Pico bench LED sheet and has no renewable hold for either light. Both acting profiles boot dark and latched. A distinct local confirmation grants one signed pulse. Once started, it ends by its local deadline even when the agent, provider or serial link goes silent, provided the board can service deadlines. There is no separate USB loss signal or immediate provider-loss cutoff. The gateway still requires an owner grant and the authority still checks approval for agent-written routines.

The ESP32 arm path sets a hardware one-shot before applying the light. Its callback clears the output when the VM services it. The loop independently checks the deadline and stop before taking more serial input. The task watchdog is fed only after a full loop pass. Its scripted timeout is 250 ms. A stalled VM can block the timer callback and software stop. The watchdog then requests a panic and recovery when feeding ends. The timeout measures from the last feed. It gives no guaranteed time to a dark LED or a completed reboot. The C3 pin is set low at firmware startup and the bench circuit has a scripted pull-down for high impedance. The CyberBrick pixel can keep its last data while powered until firmware sends black. GPIO reset alone does not send black. USB transmission can also wait on the device or host. All reset and stall timing remain unmeasured. [ESP32 console transmit implementation](https://github.com/micropython/micropython/blob/v1.29.0/ports/esp32/usb_serial_jtag.c), [NeoPixel update API](https://docs.micropython.org/en/v1.29.0/library/neopixel.html#neopixel.NeoPixel.write)

**Only the physical series stop contact cuts power independently of firmware.** The plain C3 rig breaks the LED circuit and has a separate contact for firmware sensing. Keep the stop open until the drive has returned low and the firmware stop is latched. On the bare CyberBrick core, interrupt the sole USB supply or unplug it. With an intact supply, the GPIO9 button is a software stop. Leave it released at power-up. Use no battery or attachment for this exercise.

## Build and inspect

Run `uv run python -m firmware.esp32.deploy c3-button-led /tmp/nm-c3-button-led --port "$PORT"` from `src/`. Replace the profile and choose a new output directory. The builder copies the shared node core byte for byte and fingerprints the manifest, runtime files and profile. The commands it prints copy files to an existing MicroPython filesystem and reset the board. The builder opens no port. [mpremote command reference](https://docs.micropython.org/en/v1.29.0/reference/mpremote.html)

**Not run.** Review the target before issuing any printed command. Save the board's existing files and confirm bootloader recovery first. Use [board recovery](#recovering-a-board) on subsequent installs. The running serial loop owns the console and disables the keyboard interrupt. Startup ROM text may precede valid frames. For the UART0 bridge, set the confirmed host terminal to the image's UART settings before a live check. The gateway opens the tty in raw mode and preserves its baud. The upstream console baud is 115200 (documented). A running Neuromast loop does not offer a REPL. On an unpaired board a fresh press and release opens pairing. A fresh hold of at least a scripted 10 seconds, then release, clears pairing on a read-only or already latched board. The loop sees the button only after the scripted three-second startup window and the node setup that follows it. A press already down when the loop starts is ignored, however long it lasts. So start the press at least 5 seconds after power-on, since boot overhead has no measured upper bound, and hold it for 12 seconds. If it was early, release, wait, and press again. On a paired acting board the hold counts only if the actuation stop is latched when you release, and, on the C3 rig, the stop contact is closed when the press starts. Otherwise the release does nothing. Both acting profiles boot latched; a local reset clears the latch. The wipe keeps the stop latches and, until the next reboot, what each output has already spent of its budget. Before calling the wipe a success, probe the board: `describe` on an untagged line must answer `paired: false`. These figures are scripted, not measured on a board; `tests/firmware_esp32/test_esp32_firmware.py::test_wipe_needs_a_fresh_hold_after_the_startup_window` checks them through the boot sequence. Release a strap button before restarting the board. The acting profiles require local reset after pairing plus a separate confirmation. The shared reboot budget inhibit must expire before a write.

## Evidence and owner checks

The built profiles import on MicroPython v1.29 Unix. The same serial vectors used for the Pico pass through the ESP32 serial loop with the shared scripted plant fixture. **Simulated:** all 243 vector lines replayed and all 126 output frames authenticated and matched semantically. The fixture supplies the vector's plant manifest and scripted inputs. The ESP32 profile facts and actions are checked separately with CPython fakes and the gateway.

Each profile's simulated serial diagnostic ran over a POSIX pseudoterminal. Discovery, session, manifest identity and requested reads passed. The diagnostic skipped its live-route vector fixture check. It provides read-route evidence. The acting sample and firmware tests cover refusals and cutoff. Physical wiring, reset behavior, serial enumeration, timer delivery, reed polarity and die temperature still require the owner's bench session.

For an already paired ESP32, the opt-in read-only check is
`uv run python -m pytest --board esp32 e2e/test_esp32_samples.py`.
Set `NEUROMAST_E2E_ESP32_PROFILE` to the installed profile, `NEUROMAST_E2E_ESP32_PORT` to the confirmed device path and `NEUROMAST_E2E_ESP32_LINK_KEY_FILE` to the owner's private link-key file. This check reads and performs no writes.

[Neuromast documentation index](../../docs/llms.txt).

## Recovering a board

**Unverified on hardware.** Isolate the load and close the gateway. Use the board’s reset control or cycle the sole USB supply. Keep BOOT released for normal flash boot. On a board with a UART bridge, keep the verified terminal open across reset. If the native port re-enumerates, reconnect to the verified port.
Open the terminal at the board’s console settings. Press Ctrl-C during the scripted
three-second startup window. The output starts safe before this window and binary
framing starts after it. Look for a MicroPython prompt. Pass only the confirmed port
to `uvx mpremote connect "$PORT" exec 'import os; os.rename("/main.py", "/neuromast-main.py")'`
once the prompt is available. Save the existing file first if that backup name is in use.
This leaves the loop disabled for the next reset.

If Ctrl-C misses the window, reset and try again. For an older bundle without the
window or an inaccessible REPL, follow the board-specific recovery procedure.
A factory erase deletes the filesystem and pairing state. Restore the reviewed
image and pair again after an erase. [MicroPython recovery](https://docs.micropython.org/en/v1.29.0/reference/reset_boot.html) · [ESP32-C3 image and recovery](https://micropython.org/download/ESP32_GENERIC_C3/)
