# ESP32 room sensor over TCP

Read die temperature and a door or window reed contact over an authenticated loopback socket.

## What it shows

The room-sensor profile pairs over serial. It then uses the same authenticated frames on TCP. The client reads `temperature` in Celsius and `contact` as `open` or `closed` through MCP. A disconnected contact lead reads open because the internal pull-up holds the input high. When the TCP link closes, both facts become unknown and retain their last valid values and ages.

The frame tag authenticates the sender and protects frame integrity. The facts travel in plaintext. Use a loopback IP and port or `localhost` for this sample.

## Parts and wiring

Use the scripted wiring from the [room-sensor sample](../room-sensor/README.md#parts-and-wiring). TCP adds no wiring. The simulated client requires only the development computer. [Wiring record](wiring.json).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-esp32-tcp-route-dark.svg">
  <img src="../../../docs/figures/wiring-esp32-tcp-route-light.svg" alt="TCP adds no wiring: the reed contact is still the only part you wire: candidate wiring for the esp32/tcp-route sample, a schematic of the ESP32-C3 development board's 3 used pins (GPIO4, GPIO9 and USB) and their parts." width="720">
</picture>

## Safety

- **Network-independent stop.** The room-sensor profile has no outputs.
- **Agent or provider loss.** There is no action to continue. The gateway marks facts unknown when it detects link loss.
- **Device limits.** The profile exposes read-only sensors. The TCP entry point accepts the room-sensor profile.
- **Local approval.** The sample runs no agent-written routine. Pairing requires the local button and owner approval over serial.

Acting profiles stay on serial for this exercise. Network loss and stop timing still need measurement.

## Run simulated

From `src/`, run `uv run python examples/esp32/tcp-route/client.py`. It binds an ephemeral IPv4 loopback port, reads both sensors, then simulates a Wi-Fi drop. The facts are scripted sensor values. The output masks the instance ID and age.

<!-- include: examples/esp32/tcp-route/output.txt -->
```text
simulated temperature over TCP: 34.5 Cel from <thing>/temperature
simulated contact over TCP: open from <thing>/contact
simulated link lost: both facts unknown (no_response), last-valid age <masked>
```

Simulated `neuromast doctor` and `neuromast conformance run` passed probe, authenticated session, description and both named reads. Supply `--target tcp:localhost:PORT`, `--thing "$THING"`, `--link-key-file "$LINK_KEY_FILE"`, `--read-ref temperature` and `--read-ref contact`. Use brackets if you specify an IPv6 loopback address. The named reads require the private link-key file from serial pairing. A diagnostic without the key is a discovery probe only.

## Install in the owner session

**Not run.** Use the scripted MicroPython v1.29 image target and the confirmed serial console. From `src/`, run `uv run python examples/esp32/tcp-route/bundle.py /tmp/nm-room-tcp --port "$PORT"` to build a bundle and print the commands.

The printed commands copy the bundled packages with `mpremote connect "$PORT" fs cp -r /tmp/nm-room-tcp/firmware /tmp/nm-room-tcp/neuromast :/`. Copy the manifest and digest with `mpremote connect "$PORT" fs cp /tmp/nm-room-tcp/manifest.json /tmp/nm-room-tcp/esp32-build.json :/`. Install the pairing entry with `mpremote connect "$PORT" fs cp /tmp/nm-room-tcp/main.py :/main.py` and reboot with `mpremote connect "$PORT" reset`.

Pair on the serial console first. Preserve the pairing state file when switching to the owner-managed read-only startup. Use the console recovery path before replacing startup. Pass an already connected socket and the Wi-Fi status callback to `firmware.esp32.net.run(connected_socket, wlan.isconnected)`. The adapter closes the socket when Wi-Fi drops or the peer closes. Opening a new socket is an owner startup step. [Serial and recovery guide](../../../firmware/esp32/README.md).

## First bench session

| Record | Owner check |
| --- | --- |
| Board and image | Photograph the board, pin legend and reed contact wiring. Record the MicroPython image and confirm the scripted room-sensor pin assignments. |
| Pair | Boot with the strap button released. Open the pairing window after startup and pair over serial. |
| Observe | Check die temperature, the contact state with the magnet away and near, and the producer of each fact. Close the connection and record both unknown causes and last-valid ages. |
| End | Disconnect power if the board enters the loader, the readings do not match the installed profile or an action appears. |

The evidence covers loopback with scripted sensors. Board pinout, readings, Wi-Fi setup, real-network behavior and physical loss timing remain unverified.

[Neuromast documentation index](../../../docs/llms.txt).
