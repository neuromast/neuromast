# Add a sensor board

Build a firmware bundle for a Raspberry Pi Pico board and review the commands that copy it.

**Status.** Bundle assembly is scripted. The firmware has run with simulated inputs. Verify the carrier revision, pins and vendor firmware before an owner-authorised session.

## Choose a profile

For the plant bookcase, use the [photographed-pin worksheet](../showcases/plant-bookcase/photographed-pins.md)
to choose and check a read-only profile.

For an ESP32, use the [first ESP32 tutorial](../tutorials/first-esp32.md) and the [board profile guide](write-a-board-profile.md#build-and-check).

- **`picobricks-read-reduced`.** A soil probe and a local pairing button.
- **`picobricks-read-legacy`.** Adds light, temperature and humidity for the verified legacy carrier.
- **`picobricks-read-sensors`.** Every passive sensor on the later carrier: soil, light, potentiometer, the SHTC3's temperature and humidity, and the pairing button. It drives nothing.
- **`enviro-plus`.** Observe only: temperature, humidity, pressure, gas resistance and illuminance. It has no output, so it needs no stop. It needs Pimoroni's MicroPython image.

The [firmware README](../../firmware/pico/README.md) gives the pins, wiring and limits for each profile.
Use the [dry LED bench card](../showcases/plant-bookcase/dry-led-bench.md) for the separate owner-only LED session.

## Build the bundle

Run from `src/` after installing the locked dependencies. The example uses a scripted serial port. For a later owner session, use the verified port for that Pico. [Install dependencies](../quickstart.md#read-the-first-facts)

<!-- include: examples/stories/pico-bundle/bundle.sh -->
```sh
out="$(mktemp -d)/pico-bundle"
port=/dev/cu.usbmodem-example
uv run python -m firmware.pico.deploy picobricks-read-reduced "$out" --port "$port"
test -f "$out/main.py"
uv run python - "$out/manifest.json" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert not manifest.get("actions"), "the plant bundle must be read-only"
PY
```

The script checks that the bundle has no declared actions. It writes a manifest and firmware digest. Expect these scripted copy commands. The temporary folder name varies.

<!-- include: examples/stories/pico-bundle/output.txt -->
```text
mpremote connect /dev/cu.usbmodem-example cp -r /tmp/tmp.k3JqXw0b/pico-bundle/firmware /tmp/tmp.k3JqXw0b/pico-bundle/neuromast :/
mpremote connect /dev/cu.usbmodem-example cp /tmp/tmp.k3JqXw0b/pico-bundle/manifest.json /tmp/tmp.k3JqXw0b/pico-bundle/pico-build.json :/
mpremote connect /dev/cu.usbmodem-example cp /tmp/tmp.k3JqXw0b/pico-bundle/main.py :/main.py
mpremote connect /dev/cu.usbmodem-example reset
```

## Pair and check

During an owner-authorised session, the copy commands expect MicroPython with a REPL already on the board. The owner operates the board and pairs it using the approved route. `neuromast pair --target serial:/dev/...` only probes a serial candidate. The matching bench card shows the local pairing command and physical button step. [Run an owner bench session](run-a-board-session.md#run-in-the-card-order)

## Commission the simulated plant

Use a dedicated simulator home for this exercise. The simulator starts with a pre-paired plant, a scripted wiring sheet and the setup scope on the act grant. The `--local-stop` fixture presses the simulated local stop after the node authenticates. The stop stays latched in that home.

Start it with `uv run neuromast serve --sim --act --local-stop --soil 28000 --home /tmp/neuromast-commissioning` using the simulated dry reference. Connect an MCP host and call `nm_setup`.

1. Call `candidates` and use the paired device’s `thing` in subsequent calls. For an unpaired board, `where: console` means the owner must take over. Use the local pairing command in the matching bench card.
2. Call `check` with `step` set to `wiring`, `health` and `stop_seen` in turn. All checks verify that every output domain is latched and no leases are active. The wiring check validates declared pins and voltage domains. Health checks the sensor replies. The stop check looks for a local stop report for this installation and boot.
3. Call `calibrate_point` with `thing`, `ref: soil_raw` and `label: dry`. The simulated setup takes two separate reads per reference by default. Restart the server with the same home, `--local-stop` and `--soil 18000` for the simulated moist reference. Recheck `health` and `stop_seen` on this boot, then call `calibrate_point` with `label: moist`.
4. Call `calibrate_commit` with the same `thing` and `ref`. The full dry and moist sample ranges must be separate. An active objective with the `calibrate@1` builder can then publish a `moisture_index` alongside `soil_raw`.
5. If you simulate replacing the probe, call `probe_replaced` with the same `thing` and `ref`. This voids the fit, clears pending references and suspends rules pinned to the old calibration. Collect both references again. On the same boot, the first new batch must be sampled after the replacement's device tick. If health was unavailable during replacement, setup uses the first health reply during recalibration as the cutoff. Use `status` for the current calibration and next commissioning step.

Reuse the home when simulating an unplug and reconnect with `--soil open` and then a count. The readings go unknown and recover with the same calibration.

After a probe or link failure, [check the sensor state](recover-from-a-lost-link.md#a-sensor-reading-went-unknown).

[All pages](../llms.txt)
