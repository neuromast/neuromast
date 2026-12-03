# Morning bench sessions

Commission one board at a time and record what the owner observes in the first hardware runs.

These cards have been prepared for the owner. The sample outputs and candidate
wiring are simulated or scripted. The run time targets below are scripted estimates.
They assume a confirmed board, recovery image, USB data cable and (for the last
two cards) an assembled and metered dry rig. Allow additional time for recovery or warm-up.

## Run in this order

| Session | First pass | Scripted time target |
| --- | --- | --- |
| [Pico Enviro+](01-pico-enviro-read.md) | Read the installed room sensors and shade the light sensor | Scripted 12–14 min with the correct vendor image ready |
| [ESP32 room sensor](02-esp32-room-sensor.md) | Read die temperature and open and close a reed contact | Scripted 10–15 min with the image ready |
| [Pico soil watch](03-pico-soil-unplug.md) | Establish an unplugged band, see the fault and reconnect | Scripted 20–30 min |
| [Pico series-stop LED](04-pico-led-pulse-with-stop.md) | Check the boot latch unloaded. This is the only candidate for a morning pulse, pending a reviewed owner signing route. | Scripted 15 min unloaded. Allow a scripted 25–40 min for a separately authorised witness run. |
| [ESP32-C3 button](05-esp32-c3-button-led.md) | Verify the button and boot latch with the LED detached. This is an optional follow-up. | Scripted 10–15 min unloaded |
| [PicoBricks passive sensors](06-pico-read-sensors.md) | Read soil, light, potentiometer, SHTC3 and button with no output, then open the soil probe | Scripted 20–30 min |

## Set up the desk

- Mac with uv and the project checkout open, a suitable board image and recovery
  instructions for each board, and USB data cables. Use the printed port lists to
  identify one board at a time.
- Pico Enviro+ and its compatible Pico, a plain ESP32-C3, a Pico/PicoBricks carrier,
  a normally open reed switch and magnet, the soil probe, a board-side pull-down and dry and drained-moist references.
- For LED work, a dedicated Pico, a meter, a low-current indicator and matched
  resistor, a momentary button and a latching series stop with separate sense contact.
  Keep all other loads off the desk. Keep water away from the dry rig.
- For a later pulse witness, an independently powered optical observer and a
  checked way to interrupt control data while retaining board power.
- One copy of the [results sheet](record.md) per session. Keep the private bench
  directory on the Mac for the replay/read commands and keep it out of the checkout.

If anything in a card’s **Stop if** list happens, unplug USB and stop. In a
pulse trial open the local series stop immediately as well. Record the reason
before any retry. The owner runs each hardware command and confirms the first pulse.

Save reviewed text evidence in one session folder outside the repository.
Once the owner has cleared it, a public-safe copy goes under
`examples/bench-sessions/records/`. Keep private keys, the authority and
journal databases, raw serial captures, and photos of people or rooms out of Git.
Use the MCP JSON snapshots and journal cursors as the read-route export.
Label each observed number real and retain its units. Leave unperformed checks pending.

[All pages](../../docs/llms.txt)
