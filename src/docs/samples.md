# Samples

Find a Pico, ESP32 or Jetson sample and its tutorial, evidence and owner bench card.

Run each client from `src/` using its sample README. The evidence column labels that path and links a real run where one exists. The board wiring and bench cards are scripted and await owner commissioning. For models, the recorded client uses scripted data and the separate real run measures the named Jetson setup. [Evidence labels](concepts/simulated-scripted-real.md)

| Sample | What it shows | Access | Evidence | Tutorial | Owner bench card |
| --- | --- | --- | --- | --- | --- |
| [enviro-monitor](../examples/pico/enviro-monitor/README.md) | Read the room and diagnose a sensor fault. | Read-only | Simulated | [First Pico](tutorials/first-pico.md) | [Enviro+ read](../examples/bench-sessions/01-pico-enviro-read.md) |
| [soil-watch](../examples/pico/soil-watch/README.md) | Replay and arm a measured-input soil watch. | Read-only | Simulated | [First Pico](tutorials/first-pico.md) | [Soil unplug](../examples/bench-sessions/03-pico-soil-unplug.md) |
| [led-pulse-with-stop](../examples/pico/led-pulse-with-stop/README.md) | Pulse a low-current LED with a local stop and device cutoff. | Acting | Simulated | [First Pico](tutorials/first-pico.md) | [Pico series-stop LED](../examples/bench-sessions/04-pico-led-pulse-with-stop.md) |
| [oled-notice](../examples/pico/oled-notice/README.md) | Show a fixed room notice inside display and attention limits. | Acting | Simulated | [First Pico](tutorials/first-pico.md) | [Sample worksheet](../examples/pico/oled-notice/README.md#first-bench-session) |
| [keypad-status-board](../examples/pico/keypad-status-board/README.md) | Sixteen keypad button facts and a locally stopped, device-bounded status light | Acting | Simulated | [First Pico](tutorials/first-pico.md) | [Sample worksheet](../examples/pico/keypad-status-board/README.md#first-bench-session) |
| [light-loop](../examples/pico/light-loop/README.md) | Pulse an LED toward a target light reading inside an owner-armed window. | Acting | Simulated | [First Pico](tutorials/first-pico.md) | [Sample worksheet](../examples/pico/light-loop/README.md#first-bench-session) |
| [room-sensor](../examples/esp32/room-sensor/README.md) | Die temperature and a reed contact with an explicit read fault | Read-only | Simulated | [First ESP32](tutorials/first-esp32.md) | [Room sensor](../examples/bench-sessions/02-esp32-room-sensor.md) |
| [tcp-route](../examples/esp32/tcp-route/README.md) | Die temperature and reed contact over authenticated loopback TCP, with last-valid readings after link loss | Read-only | Simulated | [First ESP32](tutorials/first-esp32.md) | [Sample worksheet](../examples/esp32/tcp-route/README.md#first-bench-session) |
| [c3-button-led](../examples/esp32/c3-button-led/README.md) | A button fact and a capped, owner-confirmed LED pulse with a series stop | Acting | Simulated | [First ESP32](tutorials/first-esp32.md) | [C3 button](../examples/bench-sessions/05-esp32-c3-button-led.md) |
| [cyberbrick-core](../examples/esp32/cyberbrick-core/README.md) | An onboard button, a capped pixel pulse and a local stop latch | Acting | Simulated | [First ESP32](tutorials/first-esp32.md) | [Sample worksheet](../examples/esp32/cyberbrick-core/README.md#first-bench-session) |
| [detect-objects](../examples/jetson/detect-objects/README.md) | Count allowlisted objects in a cropped and masked image | Read-only | Scripted · [real run](../examples/jetson/detect-objects/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [zero-shot-shelf](../examples/jetson/zero-shot-shelf/README.md) | Compare pixel difference, zero-shot labels and reference distance | Read-only | Scripted · [real run](../examples/jetson/zero-shot-shelf/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [local-search](../examples/jetson/local-search/README.md) | Rank local gateway facts and notes for a text query | Read-only | Scripted · [real run](../examples/jetson/local-search/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [read-a-label](../examples/jetson/read-a-label/README.md) | Read fixed tokens on a generated label card | Read-only | Scripted · [real run](../examples/jetson/read-a-label/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [voice-note](../examples/jetson/voice-note/README.md) | Transcribe the pinned public clip with local segment timing | Read-only | Scripted · [real run](../examples/jetson/voice-note/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [summarise-facts](../examples/jetson/summarise-facts/README.md) | Summarise typed facts with a local language model | Read-only | Scripted · [real run](../examples/jetson/summarise-facts/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |
| [camera-check](../examples/jetson/camera-check/README.md) | Time local live capture with zero frame retention | Read-only | Scripted · [real run](../examples/jetson/camera-check/results.real.json) | [First edge model](tutorials/first-edge-model.md) | — |

[Compare Jetson runs](../examples/jetson/README.md#choose-by-need) · [Plan an owner bench session](guides/run-a-board-session.md)

[Docs home](index.md) · [All pages](llms.txt)
