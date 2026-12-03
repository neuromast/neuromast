# Neuromast architecture

Neuromast gives an agent a way to set up equipment, keep track of what it measures and request an action when something changes.

## Set up the equipment

A board profile describes what a device measures, which pins it uses and which outputs it exposes. An agent can help choose a profile, prepare a firmware bundle and check the readings. A person installs the bundle and pairs the board locally. A computer running a camera model can join as a device too. Its worker can report a count or a label from an image it processes locally.

## Keep watch

The gateway records what each device reports, when it reported it and how the value was obtained. A camera model’s estimate and a probe measurement remain distinguishable. If a probe is unplugged, the gateway can show when it last had a valid reading.

An agent can propose a watch and replay it against recorded readings before arming it. While the gateway is running, it checks the watch between model calls. A change can go into a summary or notify the agent through a configured route, within the owner’s wake budget. A client can reconnect and read what changed after its saved position.

## Request an action

The agent connects through MCP. A separate device contract connects the gateway to boards, local workers and instrument adapters. The authority service checks the agent’s grant before authorising an output. The owner approves agent-written routines locally. The device or its controller enforces limits, supports a local stop and uses its own clock to end a permitted hold if supervision lapses. The gateway records the outcome under the request’s ID so another client with permission can look it up.

[Gateway specification](SPEC-v0.5-draft.md) · [Device contract](DEVICE-CONTRACT.md) · [Hardware status](../../src/docs/status.md)
