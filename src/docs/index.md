# Neuromast documentation

Neuromast lets an AI agent set up sensors and local models, watch for changes in the physical world and operate equipment within limits you set.

[Program an edge fleet](guides/edge-fleet.md) to combine a Pico, an ESP32 and a local model. Try the complete loop with simulated inputs on your laptop, then use a Jetson or another Linux host. For one sensor and a watch, start with the simulated plant.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/system-dark.svg">
  <img src="figures/system-light.svg" alt="The gateway connects the agent to devices under authority the owner holds: facts flow up to the agent host, requests flow down to the gateway, the owner approves at an authority service in its own OS account, and only a write with its signed admission reaches the board, whose firmware enforces its own limits.">
</picture>

| You are | Start here |
|---|---|
| New to Neuromast | [Read your first simulated fact](quickstart.md) |
| An agent | [llms.txt](llms.txt) |
| Reviewing safety | [Safety](safety.md), then [Status](status.md) |
| Stuck | [Troubleshooting](troubleshooting.md) or the [Glossary](glossary.md) |

Then pick a kind of page below: tutorials to learn by doing, guides for a task, reference to look something up, and concepts to understand the system. Recipes build one thing on a bench.

## Learn by doing

- [Read your first simulated fact](quickstart.md)
- [Run your first simulated Pico](tutorials/first-pico.md)
- [Run your first simulated ESP32](tutorials/first-esp32.md)
- [Read your first edge model result](tutorials/first-edge-model.md)
- [Watch a simulated input and trace a wake](tutorials/watch-and-wake.md)

## Do a task

- [Program an edge fleet](guides/edge-fleet.md)
- [Set up a site without writing JSON](guides/commission-a-site.md)
- [Operate a site and recover a lost reply](guides/operate-a-site.md)
- [Look up fleet tools and access levels](reference/fleet.md)
- [Check what an agent can change](concepts/program-revisions.md)
- [Use a Raspberry Pi Zero 2 W](guides/pi-zero-2w.md)
- [Connect a Codex agent](guides/connect-codex.md)
- [Connect Claude Code](guides/connect-claude-code.md)
- [Connect another MCP client](guides/connect-any-mcp-client.md)
- [Recover from a lost link](guides/recover-from-a-lost-link.md)
- [Watch a plant with a summary rule](guides/watch-a-plant.md)
- [Arm a trigger](guides/arm-a-trigger.md)
- [Approve a routine](guides/approve-a-routine.md)
- [Add an edge model](guides/add-an-edge-model.md)
- [Build a sensor board bundle](guides/add-a-sensor-board.md)
- [Write a board profile](guides/write-a-board-profile.md)
- [Run an owner bench session](guides/run-a-board-session.md)
- [Add an instrument adapter](guides/add-an-instrument-adapter.md)
- [Replay the Jetson camera worker](guides/set-up-the-jetson-camera-worker.md)
- [Set up the owner authority](guides/set-up-the-authority.md)
- [Replay device contract checks](guides/run-conformance.md)
- [Run the onboarding scorecard](guides/run-the-onboarding-scorecard.md)
- [Write a recipe](guides/write-a-recipe.md)

## Look up an interface

- [MCP tools, device operations, CLI, refusal codes and capabilities](reference/index.md)
- [Glossary](glossary.md)

## Understand the system

- [How readings and requests move](concepts/how-neuromast-works.md)
- [Who can decide or stop an action](concepts/who-holds-what.md)
- [How to read facts and their evidence](concepts/facts-and-evidence.md)
- [How the gateway budgets wakes](concepts/attention-and-wakes.md)
- [What simulated, scripted and real evidence show](concepts/simulated-scripted-real.md)

## Recipes and showcases

- [Recipes](recipes/index.md): build one outcome step by step, from parts to a checked result. Every recipe is a draft that has run in the simulator only.
- [Showcases](showcases/index.md): explore the plant bookcase example with simulated readings and recorded inputs.

## Samples

- [All Pico, ESP32 and Jetson samples](samples.md)
- [Owner bench session cards](../examples/bench-sessions/README.md)

## Standing pages

- [Safety](safety.md)
- [Build status](status.md)
- [Troubleshooting](troubleshooting.md)
- [Implementation README](../README.md)
- [Page index for agents](llms.txt)
