# Photograph and verify the Pico pins

Record the installed Pico carrier, verify the candidate pins and choose a read-only bundle.

**Status.** The pin choices and build commands below are scripted for a Pico (RP2040). For a [Pico 2 W](../../../firmware/pico/README.md#pico-2-w-rp2350), stop here. Its bundle and stop wiring differ. The software tests exercise the read bundles. Record actual markings and measurements at an owner-authorised dry bench. Keep the motor disconnected and the relay contacts unloaded.

## Identify the installed board

- Pico and carrier revisions, module and probe markings, cable labels __________
- Photos of both sides, silkscreen, keyed connectors and exposed headers __________
- Photo of the final installed leads with GPIO names visible __________
- Firmware image and version, selected profile, firmware digest and thing ID __________

Use GPIO numbers from the silkscreen and schematic. Record the matching physical
header or connector and confirm continuity with power off. Trace supply,
signal and return separately. Bring verified ground and a voltage-safe probe
output to the ADC before powering the Pico.

| Signal | Candidate for this build | Verified connector, reading or photo ID |
|---|---|---|
| PicoBricks soil | Legacy GP28. Some vendor examples use ADC on GP27. The reduced build uses GP28 by default and accepts verified ADC GPIO GP26, GP27 or GP28. | __________ |
| PicoBricks light | Legacy GP27 LDR. If the installed LDR occupies GP27, verify that the selected soil pin is electrically independent before proceeding. | __________ |
| PicoBricks temperature and humidity | Legacy GP11 DHT11. If the fitted module uses I²C, use the reduced plant profile and the Enviro+ room facts. | __________ |
| PicoBricks pairing button | Candidate GP10, active high. Confirm idle and pressed levels. | __________ |
| Legacy relay and motor | GP12 relay is a legacy candidate. Vendor greenhouse examples use GP21/22 for the motor and later hardware uses I²C. Record what is fitted and leave it disconnected from a load. | __________ |
| Deferred motor extension | GP17 float and GP18 driver are unverified candidates on the plant carrier. Keep the pins unassigned for this run. | __________ |
| Enviro+ room sensors | PIM635 on a compatible Pico with downward headers and the matching Pimoroni MicroPython. Verify GP4 SDA, GP5 SCL, BME688 at address `0x77` and LTR-559. | __________ |
| Enviro+ pairing button | GP12 active low. Verify button A and reserve GP13 for any later acknowledgement. | __________ |
| Enviro+ notice | Deferred. The vendor's `DISPLAY_ENVIRO_PLUS` uses GP16 data/command, GP17 select, GP18 clock, GP19 data and GP20 backlight. Approve a separate fixed-message profile locally before using the display. | __________ |
| Separate dry LED rig | GP15 LED, GP16 stop sense, GP10 local button are candidates on the dedicated bench Pico. Follow the [bench card](dry-led-bench.md) with the LED lead detached. | __________ |

Sources for the candidate layouts. [Pico datasheet](https://datasheets.raspberrypi.com/pico/pico-datasheet.pdf), [PicoBricks greenhouse example](https://picobricks.com/blogs/robotic-stem-projects/smart-greenhouse-project), [Pimoroni Enviro+ example](https://github.com/pimoroni/pimoroni-pico/blob/main/micropython/examples/pico_enviro/enviro_all.py), [Pimoroni display definitions](https://github.com/pimoroni/pimoroni-pico/blob/main/common/pimoroni_common.hpp).

## Check the soil probe

Meter supply and signal relative to the same ground through the dry, moist,
unplugged and fault cases. Keep the signal within the Pico ADC's reference range
with an input rated for the scripted 3.3 V domain. Verify the pull-down and the open-circuit signal after
the lead is removed. Use the same probe, cable, depth and potting medium for the
connected reference readings. Use the scripted target of five repeats per dry and drained-moist condition.

| State | Meter range | Raw count range | Notes |
|---|---|---|---|
| Dry reference | _____ | _____ | _____ |
| Drained-moist reference | _____ | _____ | _____ |
| Unplugged or broken signal path | _____ | _____ | _____ |
| Other safely simulated or diagnosed faults | _____ | _____ | _____ |

Record the upper end of the unplugged band and margin below the lowest
connected reading __________. The scripted default only flags a median of zero. An open socket gave a fresh count in the [Pico H RAM trial](../../status.md#first-real-board-session).
Use `--soil-open-max` with a verified upper bound to produce
`unknown / open_circuit` throughout a low-end band. If signals overlap, add
connector-presence sensing before demonstrating fault discrimination. Raw
counts support a reference-pot index after calibration. Record the calibration
and invalidate it when the probe is replaced.

## Review the bundles and record the read check

From `src/`, the scripted builder calls below print `mpremote` commands for
review. Set `PLANT_PORT` and `ROOM_PORT` to the owner-verified selectors first.
Use the legacy or reduced call for the plant. The reduced call can add
`--soil-pin` with the verified GPIO and either plant call can add
`--soil-open-max` with the verified raw cutoff.

Create a scratch parent with `out="$(mktemp -d)"`.

- Legacy plant: `uv run python -m firmware.pico.deploy picobricks-read-legacy "$out/plant" --port "$PLANT_PORT"`
- Reduced plant: `uv run python -m firmware.pico.deploy picobricks-read-reduced "$out/plant-reduced" --port "$PLANT_PORT"`
- Room: `uv run python -m firmware.pico.deploy enviro-plus "$out/room" --port "$ROOM_PORT"`

- Confirm each read node has an empty action list. Verify its profile before following the local pairing steps for that board.
- Let the Enviro+ settle at the shelf edge away from lamp heat. Record the room
  reference and compare it with fresh room readings. Use terminal notices first.
  Leave the display and microphone unused. The later display profile also needs
  an approved acknowledgement path and a proximity check.
- Record the fresh plant value, the `unknown` unplug observation and a fresh
  recovery on reconnect. Record both nodes' identities, unplug and swap their
  USB ports, and reconnect in reverse order. Check that the gateway reports the
  gaps and resumes readings under the same distinct identities.

Take your verified read-only profile to [Build the bundle](../../guides/add-a-sensor-board.md#build-the-bundle).

[All pages](../../llms.txt)
