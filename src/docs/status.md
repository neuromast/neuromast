# Build status

Check what runs in simulation, which hardware checks remain and what is still open.

**Status.** A hardware test read sensors on a Pico from a RAM-only script, then ran the read-only Neuromast sensor driver from RAM. Nothing was flashed or paired. Pairing, writes and every stop remain simulated. Real runs also include the test suite on the Mac and Jetson, plus model and live camera timings on the Jetson. [Run records and labels](concepts/simulated-scripted-real.md)

Every result here carries one run mode: **simulated** (a simulator or synthetic input), **scripted** (a declared value, fixture or recorded replay) or **real** (a recorded run on named equipment). [What each run mode supports](concepts/simulated-scripted-real.md) · [Fact kinds](concepts/facts-and-evidence.md)

## First real board session

On 27 November 2026 a hardware test used a Pico H on a PicoBricks carrier. Every item below is real.

- MicroPython v1.29 is installed on the Pico.
- Stage 0, the inert first boot, passed.
- A RAM-only script read the button, potentiometer, light sensor and SHTC3. It drove the red LED, buzzer and OLED. Nothing was written to the board's flash.
- The soil probe's signal does not reach GP28 yet. That is still being diagnosed.
- The read-only `PicoBricksSensors` driver in `firmware/pico/boards.py` ran on the Pico from RAM through `mpremote mount` and returned real readings. During that run, the open soil socket produced a count marked fresh. Nothing was flashed and nothing was paired.
- No Neuromast pairing, write or stop has run on the board.

The current driver takes the median of three ADC readings and can classify a value in a calibrated open band as `open_circuit`. The driver tests exercise that behavior with scripted inputs. [Pico sensor profile](../firmware/pico/README.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/picobricks-carrier-dark.svg">
  <img src="figures/picobricks-carrier-light.svg" alt="The PicoBricks carrier gives each part its own Pico pin; one bus carries three devices: the pin map checked on the owner's board on 27 November 2026 (real), with what the first session did on each pin. GP26, Potentiometer (ADC0): read; GP27, Light sensor (LDR) (ADC1): read; GP28, Soil probe socket (ADC2): not reaching GP28 yet; GP10, Button (active-high): read; GP0, IR receiver (idles high): not used; GP7, Red LED (benign): driven; GP20, Buzzer (passive): driven; GP6, RGB pixel (WS2812) (one pixel): not driven; GP12, Relay (switches a load): not driven; I2C0 on GP4 (SDA) and GP5 (SCL) carries SHTC3 at 0x70: read; OLED at 0x3C: driven; Motor driver at 0x22: never addressed." width="720">
</picture>

The relay and RGB pixel were not driven. No I2C scan ran, so the motor driver was never addressed. [Run a board session](guides/run-a-board-session.md)

## Built and tested in simulation

| Area | Evidence |
|---|---|
| Read-only MCP over stdio and loopback HTTP | The simulator tests check grants, facts and bearer authentication. One HTTP server serves several tokens, each under its own grant (simulated). |
| Objectives, triggers, notes and wake budget | Attention tests cover a registered fixture route and recovery by cursor. |
| Limits, stop, approvals and command recovery | The executor and loss tests exercise simulated controllers and authority. |
| Setup, routines, artifact evaluation and installation | Gateway tests exercise these paths with controlled inputs and simulated equipment. |
| H1-X2 supervised starts after gateway restart | The simulated hold reaches safe state. The strict expected failure remains open for the policy on a new supervised command. |

[Simulator tests](../tests/test_serve_sim.py) · [Attention tests](../tests/gateway/test_attention.py) · [Loss tests](../tests/gateway/test_loss_matrix.py) · [H1-X2 options](safety.md#h1-x2)

## Built but unverified on hardware

| Area | What remains |
|---|---|
| Pico and ESP32 sensor profiles and firmware | Pair the firmware with the gateway and verify each profile's readings. The PicoBricks pin map is checked; the soil input is not. |
| Dry LED bench and local cutoff | Verify the physical stop, cutoff, reset and device limits in an owner-run session. |
| Jetson canopy camera and instrument routes | Qualify the installed camera and exact instrument with their own evidence. |
| Dedicated authority placement | Verify the deployed accounts, device access and owner authenticator at the site. |

[Plant bookcase](showcases/plant-bookcase/index.md) · [Authority setup](guides/set-up-the-authority.md)

## What has run for real

- The Mac ran the test suite, including the MicroPython Unix port, with simulated equipment. [Mac run](concepts/simulated-scripted-real.md#mac-gate)
- The Jetson ran the test suite and installed-wheel diagnostics with simulated equipment. [Jetson run](concepts/simulated-scripted-real.md#jetson-gate)
- The Jetson Orin Nano Super ran real model benchmarks on JetPack 7.2.2-b56 on 27 November 2026. Offline samples used public assets or scripted inputs. The separate live camera run records aggregate timing and counts. The installed scene and its accuracy still need owner qualification. [Jetson comparison table](../examples/jetson/README.md#choose-by-need) · [Camera timing record](../examples/jetson/camera-check/results.real.json)

## Gateway response fields

Clients can use these fields to distinguish a missing reading from a device or route failure.

| Difference | Why it exists |
|---|---|
| `nm_describe` serves a `cameras` inventory. | A client can identify installed capture nodes and routes, check each input and see explicit absence. A node carries `route_conflict` when another identity advertises its route, or the route installed for it. |
| The `nm_describe` card's `next` names what changed. | It lists each camera input that is not ready, each route conflict and a grant revision that removed a scope, with the cause and next action. It is `none` when nothing needs attention. |
| Facts can carry `detail` and `last_valid.age_ms` in served results. | After link loss, clients get the cause and next action. A camera capture fact with a reused reason code names its camera state in `detail`. The retained value carries its age at the time of the read. The current value is null. |
| An `unknown` receipt can carry optional `outcome.reason`. | The durable receipt for an unconfirmed stop can distinguish `reply_missing`, `link_unavailable`, `boot_changed` and `invalid_reply`. Each leaves the outcome unknown. Existing receipts can omit the field. |
| Camera and link diagnostics reuse registry reason codes. | The registry has no dedicated codes for these states. The mappings below keep the existing vocabulary. The served state names the condition, and the cause names the code that carried it. |

| Reason code | State in this build |
|---|---|
| `open_circuit` | `absent` for a missing capture source on an installed node. |
| `warming_up` | `busy` for a capture source in use. The cause says that nothing is warming up. |
| `fault` | `permission_denied` when the capture source denied access. |
| `no_response` | `no_frame` when the link is up but no frame arrived. The cause says the link is not lost. |
| None | `no_frame` when the last frame is older than its time to live. The device reported no reason, so none is served. |
| `no_response` | `absent` when no capture node is installed. |
| `no_response` | `unknown` after a device link is lost. |

[Served inventory and schema additions](../neuromast/gateway/inventory.py) · [Receipt schema](../neuromast/data/schemas/receipt.schema.json)

## Not built

| Area | Current boundary |
|---|---|
| Remote MCP access | The HTTP server binds to loopback. Remote OAuth is absent. |
| Live model-provider supervision | The implementation can verify local presence. A host-asserted route cannot prove provider health. |
| Owner console reconciliation of an unknown serial write | The gateway can settle a command when the device supplies decisive evidence. The console has a separate recovery path for qualified instruments. |

Try the read-only path or pick a board or model exercise. [Quickstart](quickstart.md) · [Samples](samples.md)

[Docs home](index.md) · [All pages](llms.txt)
