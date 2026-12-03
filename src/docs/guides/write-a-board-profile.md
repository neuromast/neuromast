# Write a board profile

Define a board's facts and limits, build a local bundle and run the simulated device checks.

**Status.** Use the locked environment and the MicroPython Unix port for tests. Building a bundle writes local files and prints the install commands. The builders open no port.

## Define facts and limits

Start from the [Pico boards](../../firmware/pico/boards.py) or [ESP32 boards](../../firmware/esp32/boards.py). Give each sensor a stable fact ref, registry type and unit. Choose its sample interval and validity. Report an explicit reason for a missing sample. Start with an empty action list.

Register the profile in the family builder's profile list. Add the facts to its `manifest_for` function and use the same refs in the firmware sampling code. The bundle builder fingerprints the manifest and firmware together. [Pico builder](../../firmware/pico/deploy.py) · [ESP32 builder](../../firmware/esp32/deploy.py)

For an acting profile, fill out the family limits sheet. Give each output a safe value, duration and budget limits, and the stop domain. Wire a local series stop that works without the network, with a separate input for the node to latch. Test that the device reaches safe state after agent or provider loss. Keep the physical limits on the device and require local approval before any agent-written routine. See the [Pico limits](../../firmware/pico/limits.py), [ESP32 limits](../../firmware/esp32/limits.py) and [safety controls](../safety.md).

| Platform | Profile differences |
|---|---|
| Pico | Uses USB CDC and the Pico builder. Enviro+ uses the vendor image for its I²C drivers. The port supports hard timer callbacks. |
| ESP32 | Uses the image's binary serial console and the ESP32 builder. Confirm the console, ADC attenuation and boot-strap pins for the board. A stalled VM can delay a soft timer callback. Use the physical stop independently of firmware. |

Read the [Pico firmware notes](../../firmware/pico/README.md) and the [ESP32 platform comparison](../../firmware/esp32/README.md) before choosing pins or a firmware image.

## Build and check

From `src/`, run `uv sync --locked` and `sh docs/_snippets/build_board_profiles.sh`. The [script](../_snippets/build_board_profiles.sh) builds both read-only bundles in a temporary folder, then runs `neuromast conformance run`. That run replays the golden vectors against the simulated plant (nm-sim), not against your profile: it reads no profile, manifest or bundle, so a broken profile still passes it. The profile's own checks are the tests listed below.

Expected scripted build and simulated replay output:

<!-- include: docs/_snippets/build_board_profiles.txt -->
```text
scripted Pico: bundle and manifest built
scripted ESP32: bundle and manifest built
simulated plant: vector replay passed (no profile read)
```

Use the same family builder with your profile and a new directory. Review the manifest, firmware digest and printed commands. Run the profile's tests before handing off the bundle:

- Verify manifest shape and stable build, facts with units and producer, and explicit sensor faults.
- Exercise authenticated serial discovery, session, description and reads through `neuromast conformance run` on a simulated route. Inspect failures and skips in the report. Check that the bundle imports on the MicroPython Unix port, where the golden vectors replay against the simulated plant's manifest.
- For an acting profile, test wrong arguments, over-budget refusal, boot inhibition, loss and a latched local stop. Test that resetting the latch and confirming a pulse are distinct local actions.

[Pico route tests](../../tests/samples/test_pico_projects.py) · [ESP32 route tests](../../tests/samples/test_esp32_samples.py) · [Run conformance](run-conformance.md)

Use [Run a board session](run-a-board-session.md) for physical verification.

[All pages](../llms.txt)
