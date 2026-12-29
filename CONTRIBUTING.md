# Contributing to Neuromast

Contributions to the gateway, device profiles, examples and documentation are welcome.

## Set up

You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/). Run every command from `src/`:

```sh
cd src
scripts/bootstrap
```

`scripts/bootstrap` installs exactly the locked dependencies into `src/.venv`. For the MicroPython tests, put a MicroPython v1.29 unix-port binary named `micropython` on your `PATH`. Without one, those tests skip.

## Pass the gate

```sh
scripts/check
```

`scripts/check` is the one gate. It runs ruff, pyright in strict mode, the generated-file drift check, and pytest with warnings as errors and 100% branch coverage on `neuromast/contract/` and `neuromast/node/`. It ends with `== check passed`. Paste that line, with the test counts, into your pull request.

- Never edit `src/docs/reference/` or `src/neuromast/data/` by hand. Change their sources and run `scripts/generate`.
- Never delete, skip or loosen a test to pass the gate. If a new test finds a real fault you cannot fix in the same change, mark it `xfail(strict=True)` with a reason that names the finding.
- CI runs the same gate on Ubuntu and macOS with Python 3.11, 3.12 and 3.13 on every push and pull request.

The Linux MicroPython job also runs `scripts/check-wheel` from an isolated install and `scripts/check-usb` with scripted pins. The USB check uses pseudo-terminals to exercise the serial client, generated samplers, commissioning and a combined program. It fails if a required test skips. Neither check needs a physical board.

## Build the docs site

The Markdown under `src/docs/` is the only source. `src/site/` turns it into a searchable site with Zensical, in its own locked environment:

```sh
cd src/site
uv sync --locked
uv run python prepare.py
uv run zensical build -f .build/zensical.toml --clean
uv run python verify_site.py
uv run python -m http.server 8000 --bind 127.0.0.1 --directory .build/site
```

Then open http://127.0.0.1:8000/. `prepare.py` stages the pages into the ignored `.build/` folder and never edits `src/docs/`. Add a new page to its `NAV` list as well as to `src/docs/llms.txt`; `tests/test_docs_site.py` checks that they match. The docs workflow builds the same site for every push and keeps it as an Actions artifact. It publishes nothing unless the owner turns Pages on.

## Add a board profile or a sample

A board profile goes in `src/firmware/<board>/` in the style already there. Put its limits in the firmware's limits module, give scripted pins, and add tests. Mark every pin and driver detail that no one has checked on a board as unverified.

A sample goes in `src/examples/<family>/<name>/`, where the family is `pico`, `esp32` or `jetson`. It needs a `README.md`, a `sample.toml`, a client script that talks MCP and asserts its own result, the tested `output.txt`, and a test under `src/tests/samples/`. Board samples also need a `wiring.json` with `verified: false` until a board is checked.

Run the device contract's checks against the profile's route before you open the pull request:

```sh
uv run neuromast conformance run --target sim
```

Use `--target serial:/dev/...` or `--target stdio:command` for another route, and state the result and its evidence grade. Passing earns no conformance level.

## Describe your test setup

When reporting a measurement, say whether it came from a simulator, a recorded input or a physical device. For bench measurements, include the board, conditions and date.

## Hardware safety

Any sample or change where hardware acts on a model's output shows four things:

1. a local stop that works without the network;
2. a safe state when the agent or the model provider is lost;
3. limits on anything hazardous, enforced by the device or an independent controller, never by model output;
4. local approval before an agent-written routine runs.

Prefer low-energy rigs, such as an LED and a light sensor, to heaters, pumps or motors. A sample prints its flash or install commands for the owner to run. It never flashes a board or drives a real output itself. No sample may identify or track a person, keep a camera frame, or send one off the device.

## Code of conduct

Everyone who takes part agrees to the [code of conduct](CODE_OF_CONDUCT.md). Report a vulnerability as [SECURITY.md](SECURITY.md) describes, never in a public issue.
