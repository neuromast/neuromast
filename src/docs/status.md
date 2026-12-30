# Build status

Check what runs in simulation, which hardware checks remain and what is still open.

**Status.** A hardware test read sensors on a Pico from a RAM-only script, then ran the read-only Neuromast sensor driver from RAM. Nothing was flashed or paired. Pairing, writes and every stop remain simulated. Real runs also include the test suite on the Mac and Jetson, plus model and live camera timings on the Jetson. [Run records and labels](concepts/simulated-scripted-real.md)

Every result here carries one run mode: **simulated** (a simulator or synthetic input), **scripted** (a declared value, fixture or recorded replay) or **real** (a recorded run on named equipment). [What each run mode supports](concepts/simulated-scripted-real.md) · [Fact kinds](concepts/facts-and-evidence.md)

## Edge fleet checks

The [fleet guide](guides/edge-fleet.md) has a separate local deployment path. On 29 and 30 December 2026, an x86_64 Linux host ran the following checks.

| Path | Evidence and limits |
|---|---|
| Agent to fleet and existing gateway | Real stdio MCP clients and a loopback gateway with simulated sensors. The tests check visibility, deployment, history, stop and rollback. |
| [Host profiles](guides/connect-any-mcp-client.md#choose-an-agent-profile) | Nine local profiles passed first reads in a Python MCP client. [Claude Code](guides/connect-claude-code.md#check-a-fleet-connection) 2.1.358 registered the fleet profile in a disposable project. Its list and get commands reported a connected stdio server. This leaves Claude model turns and channel delivery open. Dots checks covered URL syntax only. |
| [Wake recovery](guides/operate-a-site.md#resolve-an-uncertain-turn) | Scripted host responses covered a timeout, lost completion, failed storage and a restart. An unconfirmed turn blocked further starts. Owners can inspect and settle it separately from equipment commands. |
| [Zero 2 W resource check](guides/pi-zero-2w.md) | A 512 MiB Cortex-A53 guest with no swap installed the offline wheels as an unprivileged user. It exercised preflight, refusal before approval, deployment, a scripted turn receipt, scheduled sampling, stop and reopening. The guest used a synthetic device identity. Physical memory use, timing and power behavior remain open. |
| [Codex turn](guides/connect-codex.md#wake-a-local-host) | A simulated wake launched an isolated Codex CLI 0.172.0-alpha.2 app-server turn. The host read the fresh dry index through read-only MCP. A local relay sent one numeric readback request to Qwen2.5 1.5B on an x86 CPU. The model had no tools. It returned 98, matching the simulated input. The host matched the thread, turn and completion. The next unchanged poll produced no repeat. This fixture allowed 360 seconds of freshness for CPU startup. An earlier yes/no check failed its answer assertion. The trial supports the handoff only. |
| Two board families | Real mpremote over pseudo-terminals with scripted pins on the MicroPython 1.29 Unix port. The Pico, original ESP32, ESP32-C3 and ESP32-S3 each ran in RAM and resident mode. Physical USB reset, flash, pin behavior and power-loss recovery remain unverified. |
| Raspberry Pi Zero 2 W | QEMU Cortex-A53 ran ARM64 Python 3.11 with a scripted Pi device tree and thermal zone. ARM64 mpremote read a scripted Pico. The Pi exported one computed fact to the receiving host through a restricted loopback SSH test server. The local CPU model produced a label. After link loss, ESP32 readings stayed fresh and the label cleared. GPIO lines were scripted. Physical pins, Wi-Fi and on-device resource use remain unverified. |
| Combined program | Both scripted USB sensors, a live Linux memory sample and local CPU inference ran in one cycle. The Jetson example used the Linux host setting for this trial. |
| Additional sensors | Scripted SHTC3 bus responses exercised separate checksums and a missing reply. A temporary file stood in for the Linux DS18B20 temperature reading. |
| Local Ollama | Real CPU inference with scripted readings. Qwen2.5 1.5B passed the two known answers. Two managed launches gave `inspect` and `wait` at the same room temperature with different soil inputs. Both released the port. The 0.5B model failed a check and was refused. These are smoke tests. They establish neither field accuracy nor Jetson performance. |
| Recovery and upgrade | Scripted interruptions covered an older site with unfinished operations. The new runtime paused sampling until local inspection. Two simulated sites verified that the stop shown by the CLI applied to the selected site. |

One run exposed a mismatch between checks and live prompts. An earlier instruction returned `wait` for `inspect_pot` at 26 °C when the prompt included the unit. The deployment was refused. The corrected checks include declared units. With the revised example instructions the pinned CPU model matched both advice labels at 17.2, 22, 23.5, 26, 28 and 31 °C. This tests the label mapping only.

[Scripted USB sessions](../e2e/test_fleet_usb.py) · [Combined deployment](../e2e/test_fleet_combined.py) · [Model inputs](../tests/fleet/test_model_inputs.py) · [Pi guide commands](../tests/fleet/test_zero_guide.py) · [Upgrade tests](../tests/fleet/test_migration.py) · [Two-site stop](../tests/fleet/test_show.py)

[Pi and peer tests](../tests/fleet/test_pi.py) · [GPIO tests](../tests/fleet/test_gpio.py) · [Driver tests](../tests/fleet/test_boards.py) · [Deployment tests](../tests/fleet/test_runtime.py) · [Worker tests](../tests/fleet/test_edge.py) · [Pinned model](../examples/fleet/model-site.json) · [Check inputs](../examples/fleet/model-program.json)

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
| Objectives, triggers, notes and wake budget | Attention tests cover route registration and cursor recovery. [Scheduled status tests](../tests/gateway/test_periodic_status.py) cover input health, restarts and who can read each summary. |
| Limits, stop, approvals and command recovery | The executor and loss tests exercise simulated controllers and authority. |
| [Journal recovery and retention](safety.md#journal-recovery-and-retention) | [Simulator tests](../tests/gateway/test_journal_recovery.py) cover damaged records, missing history and verified observation retention. Authorized stops still pass with a damaged journal. |
| Setup, routines, artifact evaluation and installation | Gateway tests exercise these paths with controlled inputs and simulated equipment. |
| H1-X2 supervised starts after gateway restart | The simulated hold ends on the node. A new start needs command recovery, current device health and fresh local supervision. Stop remains available. |

[Simulator tests](../tests/test_serve_sim.py) · [Attention tests](../tests/gateway/test_attention.py) · [Loss tests](../tests/gateway/test_loss_matrix.py) · [Restart tests](../tests/gateway/test_restart_supervision.py) · [H1-X2 policy](safety.md#h1-x2)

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
| `nm_describe` can list [recipe guides](recipes/index.md#find-a-recipe-from-an-agent) and look up visible calibrations. | The guide supplies reference data. No lookup approves wiring or grants permission. |
| The `nm_describe` card's `next` names what changed. | It lists each camera input that is not ready, each route conflict and a grant revision that removed a scope, with the cause and next action. It is `none` when nothing needs attention. |
| Facts can carry `detail` and `last_valid.age_ms` in served results. | After link loss, clients get the cause and next action. A camera capture fact with a reused reason code names its camera state in `detail`. The retained value carries its age when the clock can establish it. The current value is null. |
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
