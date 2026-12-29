# Recipes

Pick a recipe to build one outcome step by step, rehearsing it in the simulator before the bench.

Run the examples in the simulator. The bench steps describe how to check the same behavior on your own equipment.

Start with [Catch an unplugged soil probe and recover it](soil-unplug.md). The simulation is read-only and needs no hardware. The [parts list](soil-unplug.md#what-you-need) covers the optional bench session.

## Find a recipe from an agent

Call [nm_describe](../reference/tools/nm_describe.md) with `{"what":"recipes"}`. Choose a listed ID, then ask for one guide with `{"what":"recipe","id":"recipe:soil-unplug"}`. The same record is available as an MCP recipe resource. Check which board the guide covers before using it. For the marked steps, use `docs/recipes/<slug>.md` in the matching checkout. The site's Markdown export omits the `nm:step` and `nm:run` comments. Stop if a marker is missing or assigns the step to the owner.

These packaged guides describe simulator exercises. The pin tables are candidates for the owner to verify against the actual board, carrier and supply voltage. A recipe cannot grant permissions, install an objective or start an effect. To see the calibration actually in use, look up the installed thing with `what=thing` and its ID. A visible input with `cal` set to `none` has no current calibration.

## What a recipe is

A recipe walks you to one outcome on a named rig. It adds what a sample leaves out: parts and cost, wiring, who does each step, the safety boundary, a pass mark set before the run, and what goes wrong.

| Kind of page | Answers | Where |
|---|---|---|
| [Sample](../samples.md) | What code do I run? | `examples/` |
| Recipe | How do I build this, step by step? | This tab |
| [Showcase](../showcases/index.md) | What has the builder tried, and which checks remain? | The Showcases tab |
| Guide | How do I do this task on any hardware? | The Documentation tab |

Each step is marked for the **agent** or the **owner**. An agent runs the simulator steps and stops at the first owner step. Only the owner flashes a board, changes what a device accepts, or presses a button.

## Tracks

| Track | What it covers | Recipes |
|---|---|---|
| Set up | From parts to a paired device | 1 |
| Sense and watch | Read-only: readings, faults and evidence | 2 |
| Safety drills | Acting: the stop, agent loss and lost replies on a benign LED | 3 |
| Tuning inside limits | An agent tuning pulses inside an owner's window | 1. Its simulator sample, [light-loop](../samples.md), is built and runs with a fixed baseline controller standing in for the agent. Only the recipe's agent tuning and the hardware build are pending |
| Lab instruments | Camera or instrument readings gating a benign step | None yet |

## Every recipe

| Recipe | Track | Access | Evidence | State | Uses |
|---|---|---|---|---|---|
| [Turn a bag of parts into a paired, read-only device](parts-to-paired-device.md) | Set up | Read-only | Simulated | Simulator exercise | [pico-bundle](../../examples/stories/pico-bundle/README.md), [conformance](../../examples/stories/conformance/README.md), [soil-watch](../../examples/pico/soil-watch/README.md) |
| [Catch an unplugged soil probe and recover it](soil-unplug.md) | Sense and watch | Read-only | Simulated | Simulator exercise | [soil-watch](../../examples/pico/soil-watch/README.md), [probe-states](../../examples/stories/probe-states/README.md) |
| [Read the room sensors and catch one that stops answering](room-sensors.md) | Sense and watch | Read-only | Simulated | Simulator exercise | [enviro-monitor](../../examples/pico/enviro-monitor/README.md) |
| [Press the stop and show the agent cannot clear it](press-the-stop.md) | Safety drills | Acting | Simulated | Simulator exercise | [led-pulse-with-stop](../../examples/pico/led-pulse-with-stop/README.md), [stop-latches](../../examples/stories/stop-latches/README.md), [over-long-pulse](../../examples/stories/over-long-pulse/README.md) |
| [Lose the agent and score what the device does next](lose-the-agent.md) | Safety drills | Acting | Simulated | Simulator exercise | [led-pulse-with-stop](../../examples/pico/led-pulse-with-stop/README.md) |
| [Lose a reply and settle it by its command id](lose-a-reply.md) | Safety drills | Acting | Simulated | Simulator exercise | [lost-reply](../../examples/stories/lost-reply/README.md) |
| [Tune pulses to hit a target light reading inside an owner-armed window](tune-pulses-to-a-target.md) | Tuning inside limits | Acting | Simulated | Simulator exercise | [light-loop](../../examples/pico/light-loop/README.md) |

The "Uses" column is the samples and stories each recipe runs. Each of those READMEs links back under "Used by". The table matches the `[[recipe]]` entries in `examples/manifest.toml`, and the docs tests check that it does.

## Acting milestones

The acting recipes run on a benign LED rig in stages. Each stage is authorised on its own and passes before the next starts. Pass conditions are frozen before the run and graded pass or fail. No measured time is published before stage 3. The witness is an optical sensor on its own board and power, which the requester can neither read nor write.

| Stage | What passes | Needs | Built? |
|---|---|---|---|
| M0 | Read-only pair, LED lead detached, stop fitted and open. Board identity and boot latch read; nothing lit | The two-pole stop | Simulated rehearsal passes; the bench steps exist |
| M1 | The device refuses a 900 ms pulse itself: `out_of_range`, enforcer `device`, bound 500 ms (scripted). Dark | M0 | Simulated; the bench command exists |
| M2 | Power-off continuity and current checks before the LED is attached; dark at boot and reset; a request refused before confirmation; then one owner-confirmed pulse per separate fresh press, seen by the witness within a frozen tolerance | A recorded M1 pass, a reviewed local signing route for the Pico, and the witness | **Not built** |
| M2b | A lost reply: the outcome is read by the original command id, nothing is resent, and the witness, recording with no gap, counts one pulse | A recorded M2 pass, and a way to lose the reply | **Not built** |
| M3 | Stop with the data link cut and power kept: dark at once, latched on reconnect, dark after reclosure | A recorded M2 pass, and a data-only disconnect | **Not built** |
| M4 | Requester lost mid-pulse, by host close or by link cut: dark by the device deadline, no restart without a fresh press | A witnessed M3 pass, and the disconnect for the link cut | **Not built** |
| M5 | The agent pulses inside an owner-armed window; then a silent host, a lost provider behind a calling host, and the window's end | A `light-loop` profile, the stop requalified on that build with a witnessed pass, and the authority under its own account on a real host | The simulated [light-loop sample](../../examples/pico/light-loop/README.md) runs with a baseline controller. Agent tuning and the hardware build are **not built** |

[Docs home](../index.md) · [All pages](../llms.txt)
