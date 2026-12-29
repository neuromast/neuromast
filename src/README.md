# Neuromast

Neuromast lets an AI agent set up sensors and local models, watch for changes in the physical world and operate equipment within limits you set.

The gateway keeps a history of readings and checks your watches between model calls while it is running. Start with the simulated plant or connect an MCP client over stdio. The Pico H sensor driver has also run from RAM. [Hardware status](docs/status.md)

## Program an edge fleet

After installation, run `uv run python examples/fleet/agent.py` for a local MCP session with a simulated Pico and ESP32. It deploys a small classifier, reads its result and stops. Use `uv run neuromast fleet demo` to inspect the JSON facts. [Switch to dedicated boards, a Jetson or another Linux host](docs/guides/edge-fleet.md) · [Use a Raspberry Pi Zero 2 W](docs/guides/pi-zero-2w.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/edge-system-dark.svg">
  <img src="docs/figures/edge-system-light.svg" alt="Two sensor boards feed one local model. A Raspberry Pi Zero 2 W turns Pico readings into a dry index. A Jetson pulls that index over SSH, combines it with ESP32 temperature and runs a local model for advice.">
</picture>

On a Linux host, [set up a site](docs/guides/commission-a-site.md) from its current readings. Use [the operating guide](docs/guides/operate-a-site.md) to work with both servers on one connection, check a receipt or recover from a lost reply. The [fleet tool reference](docs/reference/fleet.md) lists access requirements.

## Install

Run the commands from `src/`, the folder with `pyproject.toml`. Install uv and Python 3.11 or later. The first sync may download dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

## Quickstart

<!-- include: docs/_snippets/first_fact.sh -->
```sh
uv sync --locked
uv run python docs/_snippets/first_fact.py
```

You will see a fresh simulated soil fact and the producer that reported it. The thing ID varies.

<!-- include: docs/_snippets/first_fact.txt -->
```text
soil_raw 24718 fresh simulated
producer: urn:nm:thing:<id>/soil_raw
```

The script closes the server and removes its temporary simulator home. [Full quickstart](docs/quickstart.md)

## Connect an MCP client

Run `uv run neuromast agent demo` to try a lost wake and a reconnect on a temporary simulated fleet. Print read-only settings with `uv run neuromast agent setup codex`. [Choose a host](docs/guides/connect-any-mcp-client.md#choose-an-agent-profile) · [Deliver and confirm a wake](docs/guides/operate-a-site.md#wake-an-agent)

Register the read-only simulator with your preferred host. [Connect Claude Code](docs/guides/connect-claude-code.md) · [Connect a Codex agent](docs/guides/connect-codex.md) · [Connect another MCP client](docs/guides/connect-any-mcp-client.md)

From `src/`, register Claude Code with the supported simulator command.

<!-- include: examples/stories/claude-code/add.sh -->
```sh
claude mcp add neuromast -- uv run --directory "$PWD" neuromast serve --sim
```

The host starts the server with `uv run neuromast serve --sim` and reads it over stdio.

Build a bundle for a board or check a read-only instrument adapter. [Sensor board guide](docs/guides/add-a-sensor-board.md) · [Instrument adapter guide](docs/guides/add-an-instrument-adapter.md) · [Troubleshooting](docs/troubleshooting.md)

## Who approves

The owner approves in the local authority console. The device enforces its own limits and local stop. [Who holds what](docs/concepts/who-holds-what.md)

## Commands

Run project scripts from this directory. For the firmware checks, add the MicroPython Unix port to `PATH`. Those checks skip when the binary is unavailable.

| Command | Purpose |
|---|---|
| `scripts/bootstrap` | Sync the locked dependencies. |
| `scripts/check` | Run lint, format, types, generated drift, tests, examples and docs checks. |
| `scripts/test` | Run pytest with optional arguments. |
| `scripts/format` and `scripts/lint` | Format or lint the source. |
| `scripts/generate` | Regenerate the package data and reference. |
| `site/prepare.py` | Build the searchable site from `site/` with `uv sync --locked`, `uv run python prepare.py`, `uv run zensical build -f .build/zensical.toml --clean` and `uv run python verify_site.py`. |

[CLI reference](docs/reference/cli.md)

## Learn more

- Run a [simulated Pico](docs/tutorials/first-pico.md), [simulated ESP32](docs/tutorials/first-esp32.md) or [recorded edge model](docs/tutorials/first-edge-model.md).
- Trace a [simulated wake](docs/tutorials/watch-and-wake.md) or pick a project from the [samples index](docs/samples.md).
- Do a task from the [docs home](docs/index.md#do-a-task).
- Look up the [tools and device operations](docs/reference/index.md).
- Understand [how readings and requests move](docs/concepts/how-neuromast-works.md).
- Build one outcome from a [recipe](docs/recipes/index.md), or try the [plant bookcase example](docs/showcases/plant-bookcase/index.md).

[Docs home](docs/index.md) · [All pages](docs/llms.txt)

<!-- mcp-name: io.github.neuromast/neuromast -->
