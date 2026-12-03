# Pico samples

Run simulated Pico projects for sensing, watching, owner-confirmed lights and a windowed light loop.

All sample results are simulated. Wiring, limits and deployment commands are scripted.
Physical bench checks are pending.

| Sample | What it shows | Acts or read-only | Parts | Bench card |
| --- | --- | --- | --- | --- |
| [Enviro monitor](enviro-monitor/README.md) | Environmental facts with units and a sensor fault | Read-only | Pico Enviro+ and compatible Pico | [Enviro read](../bench-sessions/01-pico-enviro-read.md) |
| [Soil watch](soil-watch/README.md) | Soil counts, replay before arm, wake budget and unplug detection | Read-only | PicoBricks carrier, Pico, soil probe and pull-down | [Soil unplug](../bench-sessions/03-pico-soil-unplug.md) |
| [LED pulse with stop](led-pulse-with-stop/README.md) | Owner-confirmed pulse with a hardware series stop | Acts | Pico, LED, resistor, owner button and dual-pole stop | [Series-stop LED](../bench-sessions/04-pico-led-pulse-with-stop.md) |
| [OLED notice](oled-notice/README.md) | Fixed, bounded display messages | Acts | PicoBricks, detachable SSD1306 OLED, gated power and bus, and dual-pole stop | [Sample worksheet](oled-notice/README.md#first-bench-session) |
| [Keypad status board](keypad-status-board/README.md) | Button facts and fixed light patterns with an offline stop | Acts | Pico, RGB Keypad Base, gated interposer, owner button and dual-pole stop | [Sample worksheet](keypad-status-board/README.md#first-bench-session) |
| [Light loop](light-loop/README.md) | Baseline pulses toward a target light reading inside an owner-armed window, scored by a witness sensor | Acts | Pico, LED, resistor, owner button, dual-pole stop, light sensor and a separate witness board | [Sample worksheet](light-loop/README.md#first-bench-session) |

From `src/`, run `uv run pytest -q tests/samples/test_pico_projects.py` to run all
sample clients against their checked transcripts, exercise the simulated serial
routes and build the bundles. Add the MicroPython Unix port to `PATH` for the
bundle imports and shared serial replay.

[Neuromast documentation index](../../docs/llms.txt).
