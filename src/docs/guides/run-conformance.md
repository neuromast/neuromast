# Run conformance

Replay the v0.5 golden vectors against the simulated node, or check a device route, and read the report.

**Status.** The device contract is an unapproved draft. Use the simulated replay to see which checks ran and what evidence they used.

## Replay the vectors

Install the locked dependencies, then run the replay from `src/`.

<!-- include: examples/stories/conformance/run.sh -->
```sh
uv run neuromast conformance run
```

Expected simulated counts:

<!-- include: examples/stories/conformance/output.txt -->
```text
Evidence grade simulated
Group         Pass  Fail  Skip
D               13     0     0
R                1     0     0
A                4     0     0
W                7     0     0
K               88     0     0
S                2     0     0
L                5     0     0
P                2     0     0
I                3     0     0
C                1     0     0
X               55     0     0
N                0     0     1
V                0     0     1
T                0     0     1
AR               0     0     1
placement        0     0     1
offline          0     0     1
wording          0     0     1
tools            0     0     1
gateway          0     0     1
host             0     0     1
console          0     0     1
authority        0     0     1
loss             0     0     1
spend            0     0     1
catalogue        0     0     1
```

The counts are simulated. Each row names a test group from `neuromast/data/registry/rules.json`. A skip is a check this route cannot run, such as one that needs bench evidence or a site check. Any failure prints its details and exits with the scripted status `1`. Inspect the named rule before changing the route.

Add `--rules` to print each device rule with its vector checks, route checks and pytest node IDs.
The coverage counts show rules with a mapped vector, rules with a mapped test, and rules with neither kind of evidence.
A rule can count in both checked columns. The command only runs conformance checks. Use pytest to run the cited tests.

## Check a device route

- **Paired serial board.** During an [owner-run session](run-a-board-session.md#run-in-the-card-order), the owner sets `PORT` to the verified device path, `THING` to its paired ID, `LINK_KEY_FILE` to the private link-key file and `REF` to the input name. Run `uv run neuromast conformance run --target "serial:$PORT" --thing "$THING" --link-key-file "$LINK_KEY_FILE" --read-ref "$REF"`. Keep the key with the owner. For discovery alone, omit both `--link-key-file` and `--read-ref` with their values. The session and read checks then report skips.
- **Read-only stdio driver.** Use the [tray example](add-an-instrument-adapter.md#check-a-read-only-driver) with `conformance run` in place of `doctor`. Keep the command, configuration and both `--read-ref` flags. Supply `--thing ID` if the driver command has no configuration with a thing ID.
- **Quick checks.** `neuromast doctor` takes the same `--target` and checks the local environment first.

Both external routes skip full vector replay because it requires the simulator’s fixed clock and fault controls.

## Save the report

Pass `--json report.json` to write the full report to a new file, or `--json -` for standard output. The report includes the rule map and its counts. It records each rule as passed, failed or skipped, with the reason for each skip. For a route measured on a bench, pass `--evidence-grade bench-measured` or `witnessed`, with `--evidence-reference` naming the measurement record. You declare either grade as real-run evidence. The command requires the reference but cannot check the measurement. The simulator always reports `simulated`.

Look up the [CLI flags](../reference/cli.md#neuromast-conformance-run) or [troubleshoot the diagnostic](../troubleshooting.md#checks-and-runs).

[All pages](../llms.txt)
