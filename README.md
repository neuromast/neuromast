# Neuromast

Neuromast lets an AI agent program sensor boards, deploy local models and monitor edge devices across Linux hosts through the Model Context Protocol (MCP).

**[0.5.0.dev3](src/CHANGELOG.md) · [Quickstart](src/docs/quickstart.md) · [Hardware status](src/docs/status.md) · [Agent setup](src/docs/guides/connect-any-mcp-client.md#choose-an-agent-profile) · [Before upgrading](src/CHANGELOG.md#before-upgrading)**

In the greenhouse example, a Raspberry Pi Zero 2 W reads a Pico soil probe. A Jetson combines the Pi's dry index with an ESP32 temperature reading and runs a local model. If the Pi loses its connection, the room reading still updates and the recommendation becomes unknown.

This is a development build. You can rehearse the full example with simulated inputs. Physical checks of the new samplers, the Pi link and Jetson GPU inference are still open.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/docs/figures/edge-system-dark.svg">
  <img src="src/docs/figures/edge-system-light.svg" alt="Two sensor boards feed one local model. A Raspberry Pi Zero 2 W turns Pico readings into a dry index. A Jetson pulls that index over SSH, combines it with ESP32 temperature and runs a local model for advice.">
</picture>

## Try it without hardware

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use Python 3.11 or later. This example starts a local MCP server and reads the simulated plant.

```sh
git clone https://github.com/neuromast/neuromast.git
cd neuromast/src
uv sync --locked
uv run python examples/stories/first-reading/client.py
```

Look for `soil_raw` and `button`, both marked `simulated`. [Compare the readings](#read-the-simulated-plant). Run the remaining commands from `src/`.

**Deploy a sensor program** with `uv run python examples/fleet/agent.py`. A local MCP client stages the program, checks the first cycle, reads `inspect_pot` from a small classifier and confirms sampling stopped. It needs no model download.

## Choose your hardware

To try the [Pi and Jetson setup](src/docs/guides/pi-zero-2w.md) before connecting anything, run `uv run python examples/fleet/rehearse_pi.py`. It shows which readings survive a lost link.

| Start with | What the agent can do |
|---|---|
| [A mixed fleet](src/docs/guides/edge-fleet.md#combine-both-boards-and-a-jetson) | Use both boards and a local model in one program. Check dependencies, replay inputs, deploy and roll back. |
| [Raspberry Pi Zero 2 W](src/docs/guides/pi-zero-2w.md) | Read host metrics, a digital input or an attached board. Share selected readings with a Jetson over SSH. |
| [Pico and ESP32](src/docs/guides/edge-fleet.md#program-dedicated-usb-boards) | Compile and run MicroPython for dedicated USB sensors, in RAM or as a reviewed boot sampler. |
| [A Jetson or Linux host](src/docs/guides/edge-fleet.md#deploy-a-local-model) | Check host readings, pull approved missing weights through local Ollama, validate answers and run inference. |
| [Existing equipment](src/docs/guides/edge-fleet.md#write-another-program) | Consume authenticated gateway readings or call a registered adapter for another device. |
| [Equipment with outputs](src/docs/safety.md) | Preview an action and request it through the gateway, subject to the owner's grant and the device's own limits. |

## Connect your agent

**Test a wake and reconnect.** Run `uv run neuromast agent demo codex`. The demo reopens the inbox before acknowledgement, recovers the same wake ID and checks read-only access over MCP. Try `claude-code` or `mcp` in place of `codex`. The host app stays closed. A live host or a bridge you operate must start the agent turn.

**Follow a wake through completion.** Run `uv run python examples/fleet/rehearse_turn.py` to see a read-only client check fresh simulated advice, record a result and avoid a duplicate turn. To connect your own host, [configure an owner-approved runner](src/docs/guides/operate-a-site.md#run-a-turn-on-a-wake). An uncertain result blocks automatic retries.

**Print settings for review.** Run `uv run neuromast agent setup codex` for read-only simulator settings in TOML. Add `--home PATH` for an existing fleet. Setup leaves your client files alone. Claude Code has a registration command. Other compatible clients can use generic stdio settings. Dots needs your own authenticated remote endpoint. [Choose a host](src/docs/guides/connect-any-mcp-client.md#choose-an-agent-profile) · [Wake an agent](src/docs/guides/operate-a-site.md#wake-an-agent)

On your edge host, start with **`.venv/bin/neuromast fleet commission`**. This previews a plan using the host's own readings. It leaves USB ports closed and stores nothing. [Choose sensors and set up a model](src/docs/guides/commission-a-site.md) · [Check missing inputs and hardware requirements](src/docs/guides/edge-fleet.md#read-the-preflight-result)

Register [the fleet MCP server](src/docs/guides/edge-fleet.md#connect-an-agent) for program deployment. It starts read-only. The owner can enable operating tools and review individual revisions locally. A separate watcher can keep sampling between conversations. Each result distinguishes measurements, calculations and inferences, with an expiry time and a record of simulated inputs.

The [gateway MCP server](src/docs/guides/connect-any-mcp-client.md) handles paired devices, history, watches and bounded actions. [Use one connection for both](src/docs/guides/operate-a-site.md) or register them separately. Try `uv run python examples/fleet/one_session.py` for a simulated refusal, a deployment receipt and both kinds of stop.

**Safety.** Stopping a sensor program disables future samples. To stop equipment, use the local physical stop. Gateway stops require `act` or `stop` permission. A model response is advice and cannot start an output.

[Fleet tool reference](src/docs/reference/fleet.md) · [How review works](src/docs/concepts/program-revisions.md) · [Codex](src/docs/guides/connect-codex.md) · [Claude Code](src/docs/guides/connect-claude-code.md) · [Device contract](design/v0.5/DEVICE-CONTRACT.md)

## Read the simulated plant

The [first reading example](#try-it-without-hardware) returns a sensor count and a button state. IDs and ages vary.

<!-- include: src/examples/stories/first-reading/output.txt -->
```text
soil_raw 24718 (no unit) 0.2 s old measured simulated
  from urn:nm:thing:477e32628048a536/soil_raw
button False (no unit) 0.2 s old measured simulated
  from urn:nm:thing:477e32628048a536/button
```

`soil_raw` is a sensor count. Calibrating it against a particular pot gives that number meaning. On the first run, the simulator pairs its virtual device and saves its state in `~/.neuromast/sim`.

## From a reading to a watch

From the same directory, run `uv run python examples/stories/watch-a-plant/client.py`. The example client proposes a soil watch, replays it over simulated readings and arms it for a summary. The gateway does the checking, so the model can stay idle. The default simulator saves a summary for later. On a gateway with a registered delivery route, a watch can also notify the agent when it fires, within the wake budget you set. [Follow a reading through to a wake](src/docs/tutorials/watch-and-wake.md)

## Hardware status

A Pico H has run the read-only sensor driver from RAM. The new fleet samplers ran under MicroPython with scripted pins. The local model example ran on an x86 Linux CPU with simulated sensor inputs. The Zero 2 W profile ran in ARM64 emulation with a scripted identity. Physical tests of the new drivers, the Pi link and Jetson GPU use remain open. Device pairing, agent-requested writes and stops have been tested in simulation. [Hardware status](src/docs/status.md)

[Quickstart](src/docs/quickstart.md) · [Examples](src/docs/samples.md) · [Gateway MCP reference](src/docs/reference/index.md) · [Documentation index for agents](src/docs/llms.txt)

[Apache-2.0](LICENSE) · [Contributing](CONTRIBUTING.md) · [Report a vulnerability](SECURITY.md)
