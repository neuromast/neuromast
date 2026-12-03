# Pico firmware

The Pico runs the shared node core over USB CDC with an owner-installed limits sheet.

**Status.** CPython tests use scripted pins, sensors, timers and USB. The
MicroPython Unix tests replay the serial vectors and import the built bundle.
Physical pin, driver and timing checks remain pending.

## Plant bookcase bundles

The showcase profiles and pin assignments are scripted. Start with the
[photographed-pin worksheet](../../docs/showcases/plant-bookcase/photographed-pins.md)
and use the [dry LED bench card](../../docs/showcases/plant-bookcase/dry-led-bench.md) for the
separate owner session.

| Profile | Facts | Actions |
|---|---|---|
| `picobricks-read-legacy` | Soil, light, temperature, humidity, pairing button | None |
| `picobricks-read-reduced` | Soil, pairing button | None |
| `picobricks-read-sensors` | Soil, light, potentiometer, SHTC3 temperature and humidity, pairing button | None |
| `enviro-plus` | Temperature, humidity, pressure, gas resistance, illuminance, pairing button | None |
| `bench-led` | Local pairing, reset and confirmation button | Owner-confirmed LED pulse |
| `oled-notice` | Local pairing, reset and confirmation button | Owner-confirmed fixed OLED notice |
| `keypad-status-board` | Sixteen pad button states | Owner-confirmed fixed keypad light pattern |

Pass one profile and a new local output path to `uv run python -m firmware.pico.deploy`.
The reduced profile can take a photo-verified ADC GPIO via `--soil-pin`; the
sensor profile takes only GP28. Every plant read profile accepts `--soil-open-max`
for a verified low-end unplugged band, and `--soil-pull-down` (off by default) to
enable the Pico's internal pull-down on the soil pin. The configuration is included
in the firmware digest.

### The soil pull-down (`--soil-pull-down`)

Open detection only works if an open probe reads low. An open ADC input floats, and
a floating count can land above the ceiling and pass as a fresh reading. The default
wiring assumes a board-side pull-down resistor. With `--soil-pull-down` the firmware
instead sets the internal pull-down on the soil pin right after creating its ADC
(`Pin(n, Pin.IN, Pin.PULL_DOWN)`), and keeps reading through that ADC. MicroPython keeps
a pull set after the ADC exists. The build writes `"soil_pull_down": true` to
`pico-build.json`, so the firmware digest that pairing checks also proves which wiring
the bundle expects. Every manifest is unchanged.

The internal pull-down is weak (roughly 50 to 80 kΩ, a datasheet figure) and it also
loads the probe. Measure the connected soil readings with it on, choose
`--soil-open-max` above the open band and below every connected reading, and stop if
the bands overlap. Use one pull-down, not both. The bench cards'
pre-flight block asks which one you use and measures the same way.

Even with the pull-down on, a real board on 27 Nov once gave a single stray high count
from an open probe (observed; rate unmeasured). So in every plant read profile,
`soil_raw` is the median of three back-to-back conversions: one stray sample can no
longer report an open probe as a fresh count, and a failed conversion reads `no_response`.

## PicoBricks pin map (verified on one owner board, 27 Nov, real)

The owner checked this map on one Pico H (RP2040) in the later PicoBricks carrier, with
MicroPython v1.29 (`RPI_PICO-20260824-v1.29.0.uf2`), on 27 Nov 2026. It is real for that
one board; other carriers and revisions are unchecked. The firmware constants in
`boards.py` match it, and `tests/firmware/test_pin_map.py` fails if they drift.

| Part | Pin or I²C address | Notes |
|---|---|---|
| Potentiometer | GP26 (ADC0) | Raw `read_u16` about 256 to 384 (real) |
| LDR | GP27 (ADC1) | Raw 1,800 to 8,900 depending on light (real) |
| Soil socket | GP28 (ADC2) | Floats when open: about 4,000 to 6,000 with no pull; 80 to 656, median 288, with the internal pull-down (real) |
| Button | GP10 | Active-high, internal pull-down; reads 0 released (real) |
| Red LED | GP7 | Output. No profile drives it |
| Buzzer | GP20 | Output. No profile drives it |
| WS2812 RGB LED | GP6 | Output. No profile drives it |
| Relay | GP12 | Output. Only the original `picobricks` development profile, with `--enable-relay` |
| IR receiver | GP0 | Idles high. Out of scope |
| I²C0 SDA, SCL | GP4, GP5 | Shared bus |
| SHTC3 | `0x70` | ID `0x0887` with a valid CRC (real) |
| SSD1306 OLED | `0x3C` | Written one 128-byte page at a time (below) |
| Motor driver | `0x22` | **Never addressed.** No firmware names it and nothing scans the bus |

GP15 and GP16 in the bench and notice profiles are the owner's added bench wiring (a gated
LED or display and a series-stop sense contact), not carrier parts.

### The OLED writes one page at a time

On the owner's panel a single write of the whole 1 KB framebuffer at 100 kHz raised
`OSError` (the I²C timeout), and writing one 128-byte page at a time, after setting the
column range `0x21 0 127` and the page range `0x22 0 7` (SSD1306 commands, not bus
addresses), worked (real, 27 Nov). Both OLED paths now
write that way: the status screen sends one page in 32-byte chunks, one per loop pass,
and the `oled-notice` profile sends the init stream and then eight page writes of 129 bytes,
with no `ssd1306` driver. The scripted panel in `tests/firmware/fakes.py` raises the same
timeout for any write that outlasts the bus timeout (nine clocks a byte), so a whole-frame
write fails the tests (`tests/firmware/test_oled.py`).

### Check an ADC pin's wiring (read-only)

On 27 Nov the owner's soil probe, pushed into damp soil, read a median of 288 with the
internal pull-down (the same as an open socket) and 65,535 with the pull-up (real): it gave
GP28 no path at all. `wiring_check.py` makes that two-way pull test a step of its own. From
`src/`, `uv run python -m firmware.pico.wiring 28 "$BENCH_HOME/wiring" --port "$BENCH_PORT"`
writes the check for GP26, GP27 or GP28 and prints two commands: `mpremote connect … run …`,
which sends it to the board's RAM, and a separate `mpremote connect … soft-reset`. Never
chain the soft reset onto another command in the same call: `mount . exec … + soft-reset`
raised `NameError: os` on unmount on the owner's Mac (real, 27 Nov). The check reads the
pin with each pull (31 samples after two discarded, scripted), prints both medians and
ends with `open, no path to the pin`, `connected, about N` or `weak path, about N`. It drives
no output, writes nothing to flash and leaves no pull on the pin. Its thresholds are scripted.
It refuses the Pico 2 W, whose internal pull-down is unreliable (RP2350-E9). Bench cards 03
and 06 run it before the threshold step. Tests: `tests/firmware/test_wiring_check.py`, and
the file as written on the MicroPython Unix port in `tests/test_micropython.py`. It has not
run on a board.

## Every passive sensor (`picobricks-read-sensors`)

**Scripted; its driver ran once on a board.** The owner ran `PicoBricksSensors` from a host
`mpremote mount` on 27 Nov with nothing written to flash (real); the installed, paired profile
has not run. This read-only profile is for the later PicoBricks
carrier with an SHTC3. It initializes no output pin, starts no timer and has no actions.

| Fact | Source | Unit | Unknown when |
|---|---|---|---|
| `soil_raw` | Soil socket, GP28 (ADC2) | raw count | `open_circuit` at or below `--soil-open-max`; `no_response` |
| `temperature` | SHTC3 on I²C0 | `Cel` | `no_response` on a NACK; `fault` on a bad CRC; `out_of_range` |
| `humidity` | SHTC3 on I²C0 | `%RH` | `no_response` on a NACK; `fault` on a bad CRC |
| `light_raw` | LDR, GP27 (ADC1) | raw count | `no_response` |
| `pot_raw` | Potentiometer, GP26 (ADC0) | raw count | `no_response` |
| `button` | GP10, active-high with the internal pull-down | boolean | never |

The SHTC3 sits at `0x70` on I²C0 (SDA GP4, SCL GP5) at 100 kHz with a 5 ms timeout.
Every 2 seconds (scripted) the firmware sends wake (`0x3517`), then a normal-mode
measurement with temperature first and no clock stretching (`0x7866`). It waits
15 ms, reads six bytes and sends sleep (`0xB098`). Each two-byte word carries a
CRC-8 (polynomial `0x31`, initial `0xFF`) and is checked on its own, so a bad
humidity word leaves the temperature fresh. The firmware converts
T = −45 + 175 · raw / 65536 and RH = 100 · raw / 65536, rounded to 0.01. The
gateway keeps each fact's `last_valid` while it is unknown, as it does for soil.

The motor driver at `0x22` shares this bus. The firmware names only `0x70`, plus
`0x3C` when `--status-oled` is on. It never scans the bus. A scripted bus fake in
`tests/firmware/test_boards.py` fails any other address, and a source check fails
any I²C transfer in this profile's code that names a different address. With the
status screen on, the screen opens the same I²C0 at its own 200 kHz after the board,
so the SHTC3 shares that rate. The SHTC3 is rated for faster buses.

A resistive soil probe in air is an open circuit, so it looks the same as an
unplugged one. The GP28 socket floats when open, so build this profile with
[`--soil-pull-down`](#the-soil-pull-down---soil-pull-down) and pick
`--soil-open-max` above the open band seen in pre-flight with the pull-down on,
with margin, and below every reading in soil. The IR receiver on GP0 is out of scope. The
[read-sensors bench card](../../examples/bench-sessions/06-pico-read-sensors.md)
has the owner's steps.

## Local status screen (opt-in)

**Scripted, never run on a panel.** Add `--status-oled` to a plant read build
(`picobricks-read-legacy`, `picobricks-read-reduced` or `picobricks-read-sensors`) to show the node's own
state on the PicoBricks' onboard 128×64 SSD1306. Robotistan's V1 and V2 code
drive it on I2C0, SDA GP4, SCL GP5, at address `0x3C`. The firmware alone paints it from local
state. The manifest is unchanged and exports no display, and no agent command reaches it. It
is advisory, never a safety indicator. It is off by default so that the first
bench session runs the smallest firmware. Turn it on once the plain read has passed.

A scripted frame, eight rows of sixteen characters, with the soil probe unplugged:

<!-- include: examples/pico/soil-watch/screen.txt -->
```text
PAIRED         \
ses live 0:03:40
soil    97 OPEN
btn     up FRESH



rf denied
```

- **Row 1** shows `UNPAIRED`, `PAIR OPEN  42s` (the pairing window counting down) or
  `PAIRED`. The last character turns `- \ | /` once a frame.
- **Row 2** shows the session (`none`, `pend` or `live`) and the uptime since boot. A
  spinner and clock that stop moving mean the loop has hung. The SSD1306 keeps its
  last image when the Pico stops, so a still screen is never a live one.
- **Fact rows** show the label, the raw value and the state: `FRESH`, `STALE`
  (not re-read within `nm:fresh` `max_age_s`), `UNKN` or `OPEN` (open circuit). An
  unplugged probe shows the raw count that put it in the open band.
- **Last row** shows the reason of the node's latest refusal, or `no refusal`.

Boot paints `NEUROMAST booting` over whatever image the panel kept, during the
scripted three-second REPL window. A loop that exits paints `loop stopped`.

The screen gets one bounded unit of work per loop pass. That is one sensor read, one frame
or one I2C write of at most 33 bytes (a scripted 1.5 ms at 200 kHz). It always comes after
the local button, wipe and serial work, and it skips any pass that took USB input. A new
frame comes at most once a second, and only changed rows are sent. The bus runs at a
scripted 200 kHz, Robotistan's V1 rate, with a 5 ms timeout. The screen addresses only
`0x3C`. On a V2 board the SHTC3 (`0x70`) and the motor driver (`0x22`) share this
bus. Only the `picobricks-read-sensors` profile addresses the SHTC3, and nothing
addresses the motor driver. If the panel is missing or fails, the node carries
on and tries the panel again every 30 seconds (scripted). The v0.5 `health` result has no
field for a non-fault note, so the firmware keeps the note on the device and reports
no fault. `tests/firmware/test_status.py` covers the frames, refresh cap, heartbeat,
missing panel and timing.

## Build a bundle

From `src/`, run `uv run python -m firmware.pico.deploy picobricks-read-legacy /tmp/pico-bundle --port "$PLANT_PORT"`
with the owner-verified serial port in `PLANT_PORT`.
The output directory must be new. The original `picobricks` development profile
remains available for existing fixtures and callers. It advertises a lamp
action and is outside the showcase.
The script copies C1's `node/core.py` byte for byte and writes the manifest and firmware digest.
It prints the `mpremote` commands for review without opening a serial port.
For a Raspberry Pi Pico 2 W, add `--board pico2w`; see [Pico 2 W](#pico-2-w-rp2350).

The printed commands assume a board already running the appropriate MicroPython image with an accessible REPL.
The Neuromast loop disables USB keyboard interrupts. Review [board recovery](#recovering-a-board) before first installation.
Enviro+ requires Pimoroni's MicroPython image with `pimoroni_i2c`, `breakout_bme68x` and `breakout_ltr559`.
The OLED profile needs no display driver: it writes the SSD1306 one 128-byte page at a time
(see [The OLED writes one page at a time](#the-oled-writes-one-page-at-a-time)). Review the
[display gate and stop wiring](../../examples/pico/oled-notice/README.md) before using it.

## Scripted wiring and limits

The legacy read profile assumes the GPIO DHT11 revision.
It uses GP27 for the onboard LDR and GP28 for the soil probe.
The default scripted soil input assumes a board-side pull-down that yields a low reading when the probe is unplugged; `--soil-pull-down` uses the Pico's internal one instead.
Both ADC values are raw counts. Temperature and humidity use GP11. The local button uses GP10.

The `bench-led` bundle initializes only the GP15 LED output, off. A latching
contact in series with the LED cuts actual current independently of USB and
firmware. A separate stop contact drives GP16 high when closed. Pair the board
and close the stop before pressing the local button to reset. Release the
button and wait until `health.inhibited` no longer lists `budget_lost`. Press
again to confirm one signed pulse. The scripted local confirmation window is
5 seconds. The existing device limit caps the pulse at a scripted 500 ms.
The separate original profile's optional relay requires `--enable-relay`.

The Enviro+ profile is observe-only. It assumes Pimoroni I²C on GP4 and GP5 and an active-low local button on GP12.
It reports temperature, relative humidity, pressure, gas resistance and illuminance.
A fresh press on an unpaired node opens pairing. A press held from power-on
through startup and the wipe hold clears pairing. The scripted recommendation is
15 seconds; see [wiping pairing](#wiping-pairing).

The OLED profile uses the same local reset and confirmation pattern as the
bench LED. A normally-off gate switches both display power and bus access.
The device checks the fixed message list, notice length and gap. The display,
driver and gate remain unverified on hardware.

## Pico 2 W (RP2350)

**Scripted, never run on a board.** Every figure below comes from Raspberry Pi's published
errata and notes, the MicroPython v1.29 source or the Pico SDK source. None was measured.
The node stays on USB serial, with the same device contract as the Pico H.

### Image, BOOTSEL and build

The Pico 2 W needs its own image, `RPI_PICO2_W`, at the scripted baseline v1.29.0. A Pico H
image (`RPI_PICO`) does not run on it. Only the owner installs the image. Hold BOOTSEL while
connecting USB, copy the `.uf2` to the drive that mounts, and wait for the board to reset
and come back as a serial port. The download page also lists RISC-V builds
(`RPI_PICO2_W-RISCV`). The scripted baseline is the Arm build.
[Pico 2 W image and BOOTSEL steps](https://micropython.org/download/RPI_PICO2_W/)

Add `--board pico2w` to any build, for example
`uv run python -m firmware.pico.deploy picobricks-read-reduced /tmp/pico2w-bundle --board pico2w --port "$PLANT_PORT"`.
The printed `mpremote` commands are the same. The bundle differs from a Pico H bundle in
three ways:

- `pico-build.json` gains `"variant": "pico2w"`, so the `fw` digest differs. The manifest
  and model are unchanged.
- The root `main.py` is `pico2w_main.py`. It stops before touching any pin unless the image
  reports `Raspberry Pi Pico 2 W with RP2350`. Then it runs the shared loop from
  `firmware/pico/main.py` through the pin adapter in `firmware/pico/pico2w.py`.
- The profile code (`boards.py`, `bench.py`, `keypad.py`, `limits.py`) and C1 are the same
  bytes as in the Pico H bundle.

Without `--board pico2w`, nothing changes: a Pico H bundle has the same files and the
same digest as before this variant existed. `tests/firmware/test_pico2w.py` checks both
bundles.

### Pins

Raspberry Pi gives the Pico 2 W the same pinout and board layout as the Pico W. Check the
fit on your carrier before applying power. Four RP2350 GPIOs belong to the CYW43439 wireless
chip and are not on the header:

| GPIO | Pico 2 W use |
| --- | --- |
| GP23 | `WL_ON`: wireless chip power |
| GP24 | `WL_D`: SPI data in and out, and the chip's interrupt |
| GP25 | `WL_CS`: SPI chip select. On the Pico H this pin is the onboard LED |
| GP29 | `WL_CLK`: SPI clock, shared with the VSYS/3 sense on ADC3 |

The builder refuses any profile that claims one of these pins and names the pin's role.
The adapter refuses them again at boot. No profile uses them today. `deploy.profile_pins`
lists every GPIO each profile claims, and a test checks that list against what each board
actually opens. The onboard LED is on the wireless chip (`WL_GPIO0`), reached as
`Pin("LED")`, never GP25. No profile drives it.

### RP2350-E9 and the stop

**The erratum.** On the RP2350 A2 stepping, a Bank 0 input with its input buffer enabled
can leak up to 120 µA (Raspberry Pi's figure at 3.3 V) high-side, so the internal pull-down
cannot pull a released pin low. A pin that has been high stays near 2 V and reads high.
Raspberry Pi's mitigations are an external pull-down of 8.2 kΩ or less, a pull-up, or
turning off the input buffer between reads. The A4 stepping fixes it: Raspberry Pi says
external resistors are no longer needed to pull inputs low. A3 was an intermediate stepping
that carries only some of the A4 fixes, and about 30,000 A3 chips went into Pico 2 and Pico 2 W
boards. The stepping is printed on top of the chip. MicroPython v1.29 neither reports the
stepping nor works around E9. The firmware therefore treats every Pico 2 W as affected.

**The stop sense (GP16): a firmware change.** On the Pico 2 W the stop is active-low. The
contact switches GP16 to GND, and the internal pull-up holds it high when the contact is
open. A low reading means closed, and opening the contact is a rising edge, caught by the
same hard interrupt that cuts every output.

| Board | Stop contact | Internal pull | Open contact reads |
| --- | --- | --- | --- |
| Pico H | GP16 to 3V3 | Pull-down | Open |
| Pico 2 W | GP16 to GND | Pull-up | Open, on every stepping |

Why this and not an external pull-down checked at boot:

1. The E9 leak can only push a pin up. With the pull-up, an open, broken or unwired stop
   reads open whatever the stepping. No part has to be present for that.
2. With the Pico H wiring and an external pull-down, a missing resistor or an open solder
   joint on an A2 chip makes an open stop read closed. That is the one failure the stop must
   never have. A boot check could only prove the resistor while the contact is open. It
   could not catch a joint that fails later while the contact is closed.
3. A swapped harness fails safe both ways. A Pico H harness on a Pico 2 W build always
   reads open, and so does a Pico 2 W harness on a Pico H build. The node can never be
   reset to act until the wiring matches.

The cost: a short from the sense wire to GND reads closed, where on the Pico H a short to
3V3 does. The series contact in the load path still cuts the load on its own, which is why
the sense input is never the cut. Bench card 04's stop pole B goes from GP16 to GND on a
Pico 2 W, with no external resistor.

**The pairing button (GP10): a hardware requirement, checked at boot.** The PicoBricks
button is wired active-high on the carrier, so it cannot be inverted. On an A2 chip it needs
an external pull-down of 8.2 kΩ or less from GP10 to GND. With the board unpowered, meter
GP10 to GND. If the carrier shows no pull-down, or a higher value, add one. 4.7 kΩ is a
scripted suggestion: it draws about 0.7 mA while the button is held. On a breadboard, wire
the button from GP10 to 3V3, with the resistor from GP10 to GND.

At the first released sample after boot, the adapter switches GP10 to the internal pull-up
for one read, then back. A pin that still reads low has a pull-down much stronger than the
pull-up. The check proves the resistor is there, not that it is 8.2 kΩ or less: the meter
reading stays the owner's check. If the pin reads high, the button stays released for the
rest of that boot. Nothing opens a pairing window, confirms a pulse or resets a stop, and
the `button` fact reads `false`. The v0.5 `health` result has no field for this, so the only
sign is that pairing never opens. A press at the instant of the check also fails it, until
the next boot. A button held from power-on for a pairing wipe is checked when it is
released, so the wipe still works.

The Enviro+ button (GP12, active-low with pull-up) and the keypad pads (read over I2C) are
unaffected by E9. The adapter refuses any other request for an internal pull-down, so new
code cannot come to rely on one.

### ADC and card 03

- **Pins.** GP26, GP27 and GP28 are ADC0 to ADC2, as on the Pico H. GP29 (ADC3) is the
  VSYS/3 sense shared with the wireless clock, and `--soil-pin` accepts only 26 to 28.
- **Scaling.** MicroPython v1.29 scales the 12-bit sample the same way on both chips
  (`raw << 4 | raw >> 8`), so `read_u16()` spans 0 to 65535 on both. Counts do not carry over
  from one board to another: measure the open band and the dry and moist references on the
  Pico 2 W itself.
- **E9.** `machine.ADC(pin)` calls the Pico SDK's `adc_gpio_init`, which turns off the
  pin's digital pulls and its input buffer. The E9 leak needs the input buffer on, so it
  does not reach the soil input once the firmware has opened it as an ADC. Card 03's
  board-side pull-down still sets the unplugged band. Do not read GP26 to GP28 as digital
  inputs on an A2 chip.

### Wireless transport

The Pico 2 W node ignores Wi-Fi and Bluetooth, and the CYW43439 only matters for its four
pins and the LED. A wireless transport would need these from the v0.5 spec and design:

- **Framing exists.** The device contract's `tcp` binding carries the same tagged lines over
  TCP, found by DNS-SD `_neuromast._tcp`. The tags give integrity, not secrecy, and `tcp`
  has no vectors of its own yet, for example for a split line.
- **Pairing.** Pairing is defined on `serial` only. The authority service must hold the
  serial port exclusively while `S` crosses the cable in clear (DC-27). The spec does not
  say whether a node paired over USB may then serve `tcp`. It also does not say how Wi-Fi
  credentials reach the board without passing through the agent or the driver host. A
  wireless-only node needs the password-authenticated exchange the spec defers to a later
  binding.
- **Secrecy.** Readings and commands would be visible on the local network. MicroPython on
  the RP2350 has TLS through its `ssl` module, but the spec asks for TLS only on Linux nodes.
- **Loss and the stop.** Wi-Fi drops more often than USB. Leases still end on the board's
  own timer and the stop stays wired and local, but the agent keepalive and the watchdog
  (100 ms, scripted) would need a budget for reconnects, which can block in the driver.

The current profile uses USB for pairing and communication.

## Recovering a board

**Unverified on hardware.** Isolate the load and close the gateway. Reset with the board’s reset control or cycle the sole USB supply. Reconnect to the verified port as soon as it enumerates. Keep BOOTSEL released during normal reset.
Open the terminal at the board’s console settings. Press Ctrl-C during the scripted
three-second startup window. The output starts safe before this window and binary
framing starts after it. Look for a MicroPython prompt. Pass only the confirmed port
to `uvx mpremote connect "$PORT" exec 'import os; os.rename("/main.py", "/neuromast-main.py")'`
once the prompt is available. Save the existing file first if that backup name is in use.
This leaves the loop disabled for the next reset.

If Ctrl-C misses the window, reset and try again. For an older bundle without the
window or an inaccessible REPL, follow the board-specific recovery procedure.
A factory erase deletes the filesystem and pairing state. Restore the reviewed
image and pair again after an erase. [MicroPython recovery](https://docs.micropython.org/en/v1.29.0/reference/reset_boot.html) · [RP2 recovery image](https://micropython.org/download/RPI_PICO/)

### Wiping pairing

**Scripted, not measured on a board.** Every profile clears pairing when the
local button is held through startup. The firmware reads its build file and sets
up the board, waits out the scripted three-second startup window, reads the
manifest and builds the node. Only then does the firmware loop take its first
button sample, and that sample alone decides eligibility. If the button is up
then, a later press never wipes in that boot. If it is down, the scripted
10-second wipe clock starts from that sample. Any later loop pass that sees the
button up cancels the wipe. A hold released 10 seconds after power-on therefore
does not wipe.

Press the local button before power-on, or as the board powers up, and keep it
held. The hold must last at least the startup window plus the wipe hold:
13 seconds as a scripted lower bound. Boot overhead before and after the window
has no measured upper bound, so 15 seconds is a recommendation, not a guarantee.
Keep BOOTSEL released. The wipe erases the pairing secret and the command table.
It keeps the stop latches and, until the next reboot, what each output has
already spent of its budget, so pairing again does not refill it.

Before calling the wipe a success, probe the board: `describe` on an untagged
line must answer `paired: false`. If it still answers `paired: true`, power
down, press earlier and hold longer. Pairing again needs a fresh press.
`tests/firmware/test_usb.py::test_power_on_hold_wipes_only_after_startup_plus_wipe_hold`
checks the 10-second miss and the 13-second wipe through the boot sequence.
