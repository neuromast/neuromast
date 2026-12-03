# Simulated, scripted and real

Use each evidence label to tell what a result can support.

| Label | What it records | What you can conclude |
|---|---|---|
| Simulated | A simulator, synthetic input or controlled clock produced the result. | The software behaved that way under those conditions. |
| Scripted | A configuration, fixture, rated limit or target supplied the value. | You know what was set or expected. |
| Real | A recorded software or physical run produced the result. | The named setup did what its record shows. |

A real test-suite run can exercise a simulated lamp. A scripted output limit is a declared bound. Measuring light and verifying cutoff would require a separate owner-run bench test.

A run mode is separate from a fact's kind. For example, a **scripted** image replay can yield an **inferred** fact: the kind says how the value was made, and the run mode says what the run exercised. [Fact kinds](facts-and-evidence.md)

## What has run for real

- The macOS software gate ran with the MicroPython Unix port. Its equipment was simulated. [Mac run](#mac-gate)
- The Mac first-read smoke run and the local Codex app server returned fresh simulated facts. [First read](../quickstart.md#read-the-first-facts)
- A live `codex exec` run read the simulated plant over stdio and HTTP under the read grant. [Codex live run](../guides/connect-codex.md#run-a-live-codex-agent)
- The Jetson ran the test suite and installed-wheel diagnostics with simulated device reads and vector replay. Its offline model benchmarks used public assets or scripted inputs. A separate live camera timing run retained no frames. [Jetson run](#jetson-gate) · [Model comparison](../../examples/jetson/README.md#choose-by-need) · [Camera timing record](../../examples/jetson/camera-check/results.real.json)
- A RAM-only script on a Pico H read the PicoBricks carrier's sensors and drove its LED, buzzer and OLED. The read-only sensor driver also ran from RAM. Pairing, writes and stops through Neuromast remain simulated. [First board session](../status.md#first-real-board-session)
- A Linux guest exercised local authority account isolation with simulated equipment. [Authority run](#authority-isolation)

## Run records

Each record below is a real software run with simulated equipment, unless it says otherwise.

<a name="mac-gate"></a>

- **Mac gate, 25 November 2026.** The integrated build passed the full gate on macOS with the MicroPython v1.29.0 Unix port. Every equipment behavior was simulated or scripted.

<a name="jetson-gate"></a>

- **Jetson gate, 23 November 2026.** A Jetson Orin Nano ran the suite from `src/` alone, installed with the standalone `uv` binary. The final run passed with 4 skips and no failures. An installed wheel passed `neuromast doctor` and `neuromast conformance run`. On a stock JetPack image, install `uv` first: it needs no root and no `pip`.

<a name="authority-isolation"></a>

- **Authority isolation, 24 November 2026.** A Linux guest ran the authority, gateway and an agent under three distinct accounts. Probes from the agent's account could not reach the console, the authority socket or its records. The deployed accounts still need verification at a real site.

See the remaining hardware checks and design decisions. [Build status](../status.md)

## Where this is enforced

- The simulator marks its facts in the Python client tests. [Simulator tests](../../tests/test_serve_sim.py)
- The CLI tests check the evidence grade and require a reference for an externally measured grade. [CLI tests](../../tests/conformance/test_cli.py)

[Docs home](../index.md) · [All pages](../llms.txt)
