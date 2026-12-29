# Quickstart

Read a fresh simulated soil fact and identify its producer.

**Status.** Simulated plant with read-only access. Install uv and Python 3.11 or later, then open `src/` in your shell.

For an agent that combines several boards and a model, try the [edge fleet walkthrough](guides/edge-fleet.md). A [Raspberry Pi Zero 2 W](guides/pi-zero-2w.md) can start with its own host measurements.

## Read the first facts

<!-- include: docs/_snippets/first_fact.sh -->
```sh
uv sync --locked
uv run python docs/_snippets/first_fact.py
```

Look for this simulated result on stdout. The thing ID varies and replaces `<id>`.

<!-- include: docs/_snippets/first_fact.txt -->
```text
soil_raw 24718 fresh simulated
producer: urn:nm:thing:<id>/soil_raw
```

`fresh` is the gateway's state for the reading. `simulated` is its origin. The producer identifies the simulated thing and its soil input. Pairing prints a separate line on stderr. The script closes the server and removes its temporary simulator home when it exits.

If the server fails to start, run the commands from `src/` and check stderr. [Troubleshoot startup](troubleshooting.md#the-server-does-not-start)

## See what your grant allows

Compare the simulator's read and act grants in an isolated home. [Run the scoped tools story](../examples/stories/scoped-tools/README.md)

Expected simulated output:

<!-- include: examples/stories/scoped-tools/output.txt -->
```text
read grant: nm_describe nm_observe
act grant: nm_describe nm_observe nm_objective nm_request nm_routine nm_setup
Refused by gateway: your grant does not allow this. Use the local stop immediately. Next: this needs scope act or stop; your grant holds observe. This server runs the simulator: serve with --act for the act grant.
```

The read grant can list and read facts. The act grant adds watch, request, routine and setup tools. The shared-account simulator refuses live agent writes.

## Check a lamp pulse

Rehearse a pulse with a dry run on the simulated plant. Read the lamp's bounds with `nm_describe` for `what: thing` before choosing a duration.

Check the simulated duration bound, run a dry check and read a refused live request. [Run the over-long pulse story](../examples/stories/over-long-pulse/README.md)

A dry run checks the request without starting an effect. For an owner-confirmed simulated pulse, use the console exercise. [Set up the authority](guides/set-up-the-authority.md)

## Read the outcome after a lost reply

Lose a reply in a simulator with a test authority. Read the same `cmd` until the record has a known state. [Run the lost reply story](../examples/stories/lost-reply/README.md) · [Recover from a lost link](guides/recover-from-a-lost-link.md)

## Stop an output

Latch a simulated stop on the lamp domain and read the next refusal. [Run the stop-latches story](../examples/stories/stop-latches/README.md)

## Run one combined session

To see a sensor program, an offline loss, a refused pulse and both stops on one connection, run `uv run python examples/fleet/one_session.py` from `src/`. The [operating guide](guides/operate-a-site.md#rehearse-an-agent-session) shows the tested simulated output. The client uses a new temporary home.

## Next

Connect your own host, try a board or model sample, or trace a simulated rule from its input to the wake ledger. [Connect an MCP client](guides/connect-any-mcp-client.md) · [Browse samples](samples.md) · [Watch and wake](tutorials/watch-and-wake.md)

[Docs home](index.md) · [All pages](llms.txt)
