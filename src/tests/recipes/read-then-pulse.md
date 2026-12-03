# Read the probe, then pulse the lamp

A test fixture for the recipe skill, not a published recipe: one simulated read, one pulse and one owner step.

## Steps

### 1. Compare a dry pot with an unplugged probe

<!-- nm:step actor=agent -->

Run the probe-states story in the simulator.

<!-- nm:run sim -->
```sh
uv run python examples/stories/probe-states/client.py
```

Expected output (simulated):

```text
soil_raw    dry pot       unplugged probe
value       28000         null
state       "fresh"       "unknown"
why         -             "open_circuit"
last_valid  -             28000
kind        "measured"    "measured"
simulated   true          true
```

The unplugged probe's fact, in part (simulated):

```json
{"fact": "soil_raw", "value": null, "state": "unknown", "why": "open_circuit"}
```

### 2. Pulse the lamp

<!-- nm:step actor=agent -->

Call `nm_request` with `action` `dry_run` for a 200 ms pulse on `lamp`, then with `action` `request` and a fresh `cmd`. A real device needs the owner's explicit request for live writes in this session.

### 3. Install the bundle on the board

<!-- nm:step actor=owner -->

The owner installs the reviewed bundle.

<!-- nm:run owner source=examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```
