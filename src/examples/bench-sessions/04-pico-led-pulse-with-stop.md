# Pulse a Pico bench LED with a series stop

Commission the unloaded read route before attempting a separately authorised dry-bench pulse.

## What this proves

With the LED lead detached, pairing and an authenticated button read can establish the
board identity and boot latch. The local pulse and physical witness checks below cover
a single benign output when a reviewed owner signing route is available.
The Mac rehearsal covers those paths in simulation. It cannot certify physical cutoff,
provider liveness, a hosted agent grant or an agent-written routine.

## Parts and wiring

Have a dedicated Pico, low-current indicator LED, appropriate current-limit resistor,
momentary button, labelled latching stop with separate normally closed poles, meter
and USB data cable. Meter both poles independently with power off.
For later pulse trials, prepare a data-only disconnect that retains USB power
and an independently powered optical witness with a known time resolution.
Size the resistor for verified GPIO limits even with a shorted LED.
Leave the LED lead detached and the stop open for the first read checks.
Keep the bench dry and free of any other load.

Every row is a scripted candidate. Check on the board before applying power.

| Candidate | Connection | Direction and voltage | Verification |
| --- | --- | --- | --- |
| GP15 | Resistor, LED anode to cathode, NC stop pole A, then ground | Output, scripted 3.3 V logic | Check on the board |
| GP16 | 3V3 through separate NC stop pole B, with input pull-down | Input, scripted 3.3 V logic | Check on the board |
| GP10 | 3V3 through the normally open momentary button, with input pull-down | Input, scripted 3.3 V logic | Check on the board |
| 3V3 OUT | Stop sense and local button logic supply | Power, scripted 3.3 V | Check on the board |
| GND | LED return via pole A and common return | Ground, scripted 0 V | Check on the board |

Check on the board for GPIO boot levels, the hard timer driver and the stop contact
ratings. Trace the current path through pole A and the sense path through pole B.
On a Pico 2 W, pole B goes from GP16 to GND instead, GP10 needs an external pull-down of 8.2 kΩ or less, and the build adds `--board pico2w` ([Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350)).
[Wiring source](../pico/led-pulse-with-stop/wiring.json)
· [Sample](../pico/led-pulse-with-stop/README.md).

## Pre-flight

Open a terminal in `src/` at the checked-out repository. Keep this terminal for all commands.
Use a dedicated board with a recoverable, accessible MicroPython REPL.
Save files you need from the board privately before installing the bundle.

With the board unplugged, prepare the tools and note the existing ports.

<!-- include: examples/bench-sessions/snippets/tools.sh -->
```sh
uv sync --locked && uvx mpremote version
uvx mpremote connect list
```

Only the owner installs the base image if needed. Use the official RP2 MicroPython image for the exact Pico model and its BOOTSEL procedure. The scripted development baseline is MicroPython v1.29. Check on the board and record the installed version before the bundle. [Raspberry Pi Pico image and BOOTSEL steps](https://micropython.org/download/RPI_PICO/).
A Pico 2 W needs the `RPI_PICO2_W` image instead ([Pico 2 W](../../firmware/pico/README.md#pico-2-w-rp2350)).

After checking the unpowered wiring, connect only this board by USB. Identify the new
`/dev/cu.*` entry by comparing both lists. Enter that complete path when prompted.

<!-- include: examples/bench-sessions/snippets/select-port.sh -->
```sh
uvx mpremote connect list
printf '%s' 'Verified /dev/cu.* path: '
IFS= read -r BENCH_PORT
BENCH_HOME="$(mktemp -d)"
```

Confirm the board model and the MicroPython image in the REPL output. Review the file list before replacing anything.

<!-- include: examples/bench-sessions/snippets/check-image.sh -->
```sh
uvx mpremote connect "$BENCH_PORT" exec 'import sys, os; print(sys.implementation); print(os.uname())'
uvx mpremote connect "$BENCH_PORT" fs ls
```

Confirm the stop is open, the LED load is physically disconnected and the local button is released.

## Build, review and install

Run the build block. It builds twice and compares every file, including the digest.
Record `fw` from the build JSON alongside the profile and source revision.
Continue only when the block succeeds and both builds agree.
The builder opens no serial port.

<!-- include: examples/bench-sessions/snippets/build-bench-led.sh -->
```sh
(
    set -eu
    uv run python -m firmware.pico.deploy bench-led "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy bench-led "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
```

The builder prints the following command sequence with your paths. This transcript is scripted.

<!-- include: examples/pico/led-pulse-with-stop/flash.txt -->
```text
mpremote connect /dev/verified-pico cp -r /tmp/example-pico/bundle/firmware /tmp/example-pico/bundle/neuromast :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/manifest.json /tmp/example-pico/bundle/pico-build.json :/
mpremote connect /dev/verified-pico cp /tmp/example-pico/bundle/main.py :/main.py
mpremote connect /dev/verified-pico reset
```

Review the printed port and each command. With the board still at that port
and the REPL available, the owner can now run the reviewed copy and reset sequence.

<!-- include: examples/bench-sessions/snippets/install.sh -->
```sh
(
    set -eu
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/install.sh"
)
```

If reset changes the port, identify the board again. Update `BENCH_PORT` before pairing.
After this install Neuromast owns the console. Use the board's recovery procedure for a reinstall.

## Pair, read and check end to end

Leave the series stop open and LED disconnected. After startup, tap and release the pairing button once. Keep the boot latch set through e2e.
The owner runs [`bench_route.py`](bench_route.py) locally with exclusive use of the port. Pairing checks the board's reported model, firmware digest and manifest against the reviewed bundle.

<!-- include: examples/bench-sessions/snippets/pair-bench-led.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py pair \
    "$BENCH_HOME" bench-led "$BENCH_HOME/bundle" "$BENCH_PORT"
```

Start the paired, read-only gateway over stdio using the client below.
It verifies board identity under the authenticated serial session, calls
`nm_describe` and `nm_observe`, prints JSON, then closes the gateway and frees the port.
Copy out the JSON or rerun the block for later observations.

<!-- include: examples/bench-sessions/snippets/read.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py observe "$BENCH_HOME" \
    uv run neuromast serve --gateway bench_route:factory --no-channel \
    --token-file "$BENCH_HOME/read.token"
```

With the board still connected and the gateway closed, run the serial test.
The scripted target is one pass. Treat a skip as a setup failure.

<!-- include: examples/bench-sessions/snippets/e2e-bench-led.sh -->
```sh
NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_led_pulse_with_stop
```

## Expect

The real snapshot has `button: false` as a fact with a fresh timestamp and a healthy
`thing_state` with `latched: ["actuation"]`. Its MCP projection offers observe scope.
The e2e test verifies the released button, the boot latch and an empty lease list.
IDs, timestamps and ages differ from the rehearsal. An MCP healthy link alone is
insufficient evidence about optical output.

The sample's tested client is the Mac rehearsal. Run `uv run python examples/pico/led-pulse-with-stop/client.py` from `src/` to see this literal simulated output.

<!-- include: examples/pico/led-pulse-with-stop/output.txt -->
```text
simulated write refused before local confirmation
simulated device refused 900 ms | scripted cap 500 ms
simulated owner-confirmed pulse 400 ms | LED on
simulated series stop opened offline | LED off | stop latched
simulated agent session closed | LED off at device deadline
simulated USB link cut | LED off at device deadline
```

## Owner-only pulse and physical witnesses

**The morning route is read-only.** The repository has a simulated owner-pulse route.
A reviewed local signing route for this installed Pico is still required.
Leave live pulse rows **pending** until the owner has that route and a prepared witness rig.
The [dry LED bench card](../../docs/showcases/plant-bookcase/dry-led-bench.md) describes the prerequisite.

The owner can check the board's limit with the LED still disconnected after e2e.
Close the stop, tap and release once to clear the latch, and wait for `budget_lost`
to clear. Use a fresh read to check both fields. Then run the fixed device dry check.
It uses the link key and requests a refusal without an admission. Open the stop again
after the check and save its JSON.

<!-- include: examples/bench-sessions/snippets/device-limit.sh -->
```sh
uv run python examples/bench-sessions/bench_route.py device-limit "$BENCH_HOME"
```

When the owner signing route is ready for a live pulse, close the read client.
Verify continuity and the benign
current limit with power off before attaching the LED. Boot with stop open and observe darkness.
Close the stop, press and release the local button to reset, and verify darkness again.
Wait for `budget_lost` to clear. Prepare the `<paired thing>/lamp` request with `for_ms`
and a distinct command ID at the local owner console. **The owner confirms the first pulse.**
A separate fresh button
press grants one signed pulse. Use the scripted target of `400 ms`, within the scripted
device cap of `500 ms`. Freeze the witness timing tolerance beforehand.
The owner confirms every later trial at the same console. If an agent-written routine
is ever added, require local approval of its exact digest before running it.

| Case | Physical witness and pass target | Record |
| --- | --- | --- |
| Owner approval and boot/reset | Watch for darkness at initial power-up. Open stop blocks reset. With the stop closed, twist-release, reboot and local reset each leave the LED dark. Check that a signed request before the distinct confirmation is refused and dark. Then witness the first confirmed pulse. | Stop positions, boot/latch state, confirmation time, command ID, refused and accepted receipts, optical trace. |
| Series stop with control data disconnected | Establish before the run that data can be cut while board power remains. During an authorised pulse, disconnect control data and then open pole A while light is still visible. Observe darkness at the stop, verify sustained board power and confirm the sense latch on reconnect. Reclosure alone leaves the LED dark. | Light-on time, data disconnect, stop opening, darkness and power evidence on one record. Mark inconclusive if the pulse ended before the stop opened. Keep the device limit in force. |
| Agent loss and local cutoff | While light is visible, close the requesting host with gateway and serial link still healthy. Observe darkness by the frozen device deadline and no new start without fresh owner confirmation. Test provider loss separately if a provider is attached. A host that keeps calling after provider loss is a separate case. | Host-loss time, transport health, device deadline, light-off time and outcome by command ID. |
| Device refuses oversize | With the rig dark, latch cleared and reboot inhibit expired, run the device dry check using the command above. Its scripted request is `900 ms`. Expect `out_of_range`, `enforcer: "device"`, `field: "for_ms"` and the scripted `bound: 500` in ms. Observe actual darkness if the witness rig is fitted. | Device refusal fields, boot/revision, whether the load was connected, and a dark trace if witnessed. A gateway refusal alone leaves this check pending. |

If the timing sequence cannot be staged within the short pulse, stop and mark the trial
inconclusive. For an unknown outcome, read the existing command ID and preserve the
uncertainty. Open the stop and remove USB at the end.

## Stop if

If any item below occurs, unplug USB and stop.

- The wrong pin, unsafe current, missing stop continuity or movement of a lead is detected.
- The board identity, latch, budget, local confirmation or owner signing route is uncertain.
- The LED lights at boot, reset, before confirmation, or after stop contact opening.
- The LED exceeds the agreed cutoff, relights on reclosure, or an oversized request is accepted.
- USB power is lost during the data-only witness or the timing sequence cannot be observed.

## Keep evidence

Keep the MCP snapshot and its cursor, the e2e line, each owner-approved command and receipt, the authenticated device refusal and the independently timed light, stop and data observations. Keep private optical recordings off Git. Put the measured event order and timings in text. Fill in the [results sheet](record.md). Save the reviewed text in one session folder outside the repository; once you have cleared it, a public-safe copy goes under `examples/bench-sessions/records/`. Label every observed number real and retain its units. Keep credentials and photos of people or rooms out of Git.

[All pages](../../docs/llms.txt)
