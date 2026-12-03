# ESP32 samples

Run simulated ESP32-C3 projects for a reed contact, a bench LED and a CyberBrick core.

All sample results are simulated. Wiring, limits and deployment commands are scripted.
Physical bench checks are pending.

| Sample | What it shows | Acts or read-only | Parts | Bench card |
| --- | --- | --- | --- | --- |
| [Room sensor](room-sensor/README.md) | Die temperature, door contact and an explicit read fault | Read-only | ESP32-C3, normally open dry reed switch, magnet and USB data cable | [Room sensor](../bench-sessions/02-esp32-room-sensor.md) |
| [C3 button LED](c3-button-led/README.md) | Local confirmation, device limits and a physical series stop | Acts | ESP32-C3, owner button, indicator LED, resistor and dual-pole stop | [C3 button and LED](../bench-sessions/05-esp32-c3-button-led.md) |
| [CyberBrick core](cyberbrick-core/README.md) | Onboard button and bounded status pixel | Acts | Bare CyberBrick core and switchable USB supply | [Sample worksheet](cyberbrick-core/README.md#first-bench-session) |

From `src/`, run `uv run pytest -q tests/samples -k esp32` to run the sample
clients against their checked transcripts and exercise the simulated serial routes.

[Neuromast documentation index](../../docs/llms.txt).
