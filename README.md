# Neuromast

Neuromast lets an AI agent set up sensors and local models, watch for changes in the physical world and operate equipment within limits you set.

“Tell me when the basil needs water.” An agent can help you calibrate a soil probe, choose what counts as dry for that pot and test the watch against past readings. While the gateway is running, it keeps watch between conversations. If the probe comes loose, the gateway records when it last had a good reading and why the current value is unknown.

The same setup works with more than probes. A local camera model can report which pockets of a parts tray look empty. A bench instrument can report the outcome of a run. An agent with permission can pick up that history in a later session, even if a different agent started the job.

## Read your first sensor

Start on your laptop with a simulated plant. You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/getting-started/installation/). The example runs locally without a board, model account or API key.

```sh
git clone https://github.com/neuromast/neuromast.git
cd neuromast/src
uv sync --locked
uv run python examples/stories/first-reading/client.py
```

The client starts a local MCP server and reads the soil probe and button. Example output from the simulator (the IDs and ages vary):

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

## What you can build

| Project | Try it |
|---|---|
| A sensor board your agent can help set up | [Prepare a Pico firmware bundle](src/docs/guides/add-a-sensor-board.md) or [try a simulated ESP32](src/docs/tutorials/first-esp32.md). You install the firmware and pair the physical board locally. |
| A parts shelf that a local camera model can check | [Read object counts from recorded inputs on an edge worker](src/docs/tutorials/first-edge-model.md) |
| A bench tool that checks whether a requested action fits a device’s limits | [Preview a lamp pulse and read the reason for a refusal](src/examples/stories/over-long-pulse/README.md) |

## Connect your agent

Register the local server with [Codex](src/docs/guides/connect-codex.md), [Claude Code](src/docs/guides/connect-claude-code.md) or [another MCP client](src/docs/guides/connect-any-mcp-client.md). Start with the read-only simulator. Try asking **“Which sensors can you see, and how old is each reading?”**

Agents use the Model Context Protocol (MCP) to talk to the gateway. Boards, local workers and instrument adapters use a separate [device contract](design/v0.5/DEVICE-CONTRACT.md). You can change agent clients and keep the same devices, watches and history.

On the simulated lamp bench, you approve an agent-written routine locally. The device limits each pulse, ends it on its own clock if the agent goes quiet and can stop locally without a network connection. Each request has an ID, so an agent that misses a reply can look up the outcome. [Try the lost-reply example](src/examples/stories/lost-reply/README.md)

A Pico H has run the read-only sensor driver from RAM. Device pairing, agent-requested writes and stops have been tested in simulation. [Hardware status](src/docs/status.md) · [How action controls work](src/docs/safety.md)

[Quickstart](src/docs/quickstart.md) · [Examples](src/docs/samples.md) · [MCP tool reference](src/docs/reference/index.md) · [Documentation index for agents](src/docs/llms.txt)

[Apache-2.0](LICENSE) · [Contributing](CONTRIBUTING.md) · [Report a vulnerability](SECURITY.md)
