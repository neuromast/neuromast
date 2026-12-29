# Lose a reply and settle it by its command id

Lose the reply to a pulse request, read its journal state by the original command id until it settles, and never resend.

When a reply is lost, the requester does not know whether its pulse ran, and sending it again could pulse twice. What this page shows is the journal: the outcome reads `unknown`, then `completed` once the node reports, under one receipt, and nothing is sent again. That is a reported state, not a pulse count. Counting pulses optically belongs to the bench trial (M2b), and an exactly-one verdict there needs the witness recording without a gap.

The device's own guard is narrower than it sounds. It answers a repeat of a command id it still holds with the first result, and does not act again. It holds only recent commands (at least 8 on a Pico, scripted). After an eviction or a reboot it answers `unknown`, and an unresolved command then stays unknown: it must not be resent. A new attempt is a new command id.

**Recipe · Acting · Simulated · Pico · Simulator exercise · Bench verification pending**

**This page stays a draft until milestone M2b passes on a board.** Every result here is simulated. The bench step needs pieces that are not built yet, and the page says so where they would go. The milestones are listed on the [recipes index](index.md#acting-milestones).

## What you will have

- A simulated pulse whose reply, and the read that follows, are both lost. Its journal state reads `unknown`, then `completed` with basis `reported` once the node reports, under the same receipt.
- Simulated proof that a repeat of a command id the device still holds returns the first outcome, and that the same id on another output is refused.
- The pass condition for the bench trial, frozen before any run.

## What you need

| Part | Role | Cost | Have or buy |
|---|---|---|---|
| Nothing | The simulator steps need no hardware | none | |
| The rig from [Press the stop](press-the-stop.md) | Node, stop, LED and button. Step 3 needs its M0 and M1; the bench trial needs a recorded M2 pass first | See that page | Build first |
| Photodiode witness on its own board and power | Counts the pulses in the bench trial; the requester cannot read or write it | £1.06 ex VAT for the BPW34 (Farnell, quoted 27 Nov 2026); a spare Pico | Buy after M1 |

- Software: this repository, Python 3.11 or later, and uv ([uv installation](https://docs.astral.sh/uv/getting-started/installation/)).
- **Run every command from `src/`.** Run `uv sync --locked` once first.
- Background reading: [Recover from a lost link](../guides/recover-from-a-lost-link.md#a-request-lost-its-reply).
- No hardware? Steps 1 and 2 run in the simulator.
- Times are estimates. Nobody has timed this recipe: about 10 minutes in the simulator.

## Who does what

| | Does |
|---|---|
| Owner | Chooses the command id at the local console and writes it on the sheet before sending, confirms the pulse with a fresh local press, arranges for the reply to be lost after dispatch, reads the outcome by that id, and reads the witness |
| Agent | Runs the two simulator steps and reports what they print. It has no bench step in this recipe |
| Device (Pico) | Keeps a table of recent command ids, at least 8 on a Pico (scripted). A repeat of an id it still holds gets the first result, marked `dup`, and does not act. The same id on another output is refused as `command_conflict`. An evicted id, or one from before a reboot, reads `unknown` |
| Gateway | Journals each command as dispatching before it leaves. Reports a lost reply as `unknown` with a do-not-resend hint, reads by command id, and settles the command when the device reports. If the device answers `unknown`, the command stays unknown and is never sent again; its reservation stays charged until a budget period passes or the owner reconciles it |

Each effect in this recipe:

| Effect | Authorised by | Requested by | Witness |
|---|---|---|---|
| Step 1's pulse (simulated) | The story's fixture window, `approval:lamp-window-1`, through an in-process authority that stands in for one under its own account | The story's MCP client, with the command id it chose, `basil-blink-1` | The simulated node's report; not independent, and not a count |
| The bench trial (not built) | The owner, by a fresh local press | The owner at the console, with a command id the owner chose and recorded | The photodiode witness, recording without a gap, counts pulses |

## Safety boundary

| Safety fact | Where it lives on this rig | How it was checked | Evidence |
|---|---|---|---|
| Local stop that works without the network | Pole A of the stop, in series with the LED current | [Press the stop](press-the-stop.md), steps 1 to 4 | Simulated. Not yet checked on a board |
| Safe state when the agent or model provider is lost | The device ends each pulse on its own timer. The agent keepalive is the armed window's idle time | [Lose the agent](lose-the-agent.md), steps 1 and 2 | Simulated. Not yet checked on a board; provider supervision is not built |
| Limits enforced by the device or an independent controller | The Pico caps each pulse at a scripted 500 ms, and acts at most once per command id it still holds | [Press the stop](press-the-stop.md), step 1 for the cap. Step 2 below for duplicate commands | Simulated |
| Local approval before an agent-written routine runs | The owner approves a routine's exact digest at the local console. This recipe runs no routine | `tests/gateway/test_routines.py::test_mcp_runs_only_the_approved_installed_routine_bytes` | Simulated |

This recipe drives one low-current indicator LED and nothing else. Never resend a command to find out what happened; read it by its id. **If anything in "What can go wrong" marked Stop happens, open the stop, unplug USB and stop.**

## Steps

Every bench step below follows [bench card 04](../../examples/bench-sessions/04-pico-led-pulse-with-stop.md): keep it open for its parts, wiring and preconditions.

### 1. Lose the reply and read by command id

<!-- nm:step actor=agent -->

The fixture drops the pulse reply and the gateway's subsequent read by command ID.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/lost-reply.sh -->
```sh
uv run python examples/stories/lost-reply/client.py
```

After the first lookup the fixture advances its simulated clock by 500 ms and starts polling. That makes the unresolved state visible on the first read. A physical device could report the outcome earlier.

Expected output (simulated, receipt numbers can vary)

<!-- include: examples/stories/lost-reply/output.txt -->
```text
nm_request: unknown rcpt:0005
nm_observe mode=command: unknown rcpt:0005
nm_observe mode=command: completed reported rcpt:0005
```

These are journal states, not a pulse count. The first two lines report an unknown outcome. The third comes after the node reports the pulse's end: `completed`, basis `reported`, under the same receipt. The only witness here is the simulated node's own report, so nothing counted the pulse independently. The client sends the pulse once and only reads after that; it never resends.

### 2. Repeat the same command id

<!-- nm:step actor=agent -->

Two tests. On the node, a dry repeat of a recorded command id returns the first result marked `dup`, and the same id on another output is refused as `command_conflict`. Through MCP, against a stand-in gateway, a retry with the same id returns the first receipt and records one effect.

<!-- nm:run sim -->
<!-- include: docs/recipes/_snippets/one-command-tests.sh -->
```sh
uv run pytest -q tests/test_node.py::test_retries_and_dry_runs_of_a_recorded_cmd tests/mcp/test_mcp_tools.py::test_a_retry_with_the_same_cmd_returns_the_first_outcome_and_acts_once
```

Expected output (simulated; the duration varies and the gate masks it):

<!-- include: docs/recipes/_snippets/one-command-tests.txt -->
```text
..                                                                       [100%]
2 passed in <seconds>s
```

**This covers retained commands only.** The device's table keeps at least 8 commands (scripted) and evicts the oldest finished one first. A read of an evicted command, or of one from an earlier boot, answers `unknown`. The command then stays unknown: it must not be sent or admitted again, and a new attempt is a new command id. Two gate tests that this step does not run cover it: `tests/test_node.py::test_a_full_table_of_running_commands`, in which an evicted command reads `unknown`, and `tests/gateway/test_executor.py::test_a_reply_lost_for_good_is_unknown_and_its_retry_starts_nothing`, in which a retry of an unknown command is answered from the journal and the cable sees no second write.

### 3. Commission the rig and check its limit

<!-- nm:step actor=owner -->

**Owner.** Do steps 5 and 6 of [Press the stop](press-the-stop.md): a read-only pair with the stop open (M0), then the device's own 900 ms refusal (M1). Keep their outputs, and this recipe's trial record, in the one session folder that page's step 5 sets up. Do not go on until both pass.

### 4. Lose a real reply and count the pulses (M2b, not built yet)

<!-- nm:step actor=owner -->

**Owner, later.** One fresh trial, authorised by a fresh local press. It needs the reviewed local signing route and the witness from M2, and a way to lose the reply after dispatch. **None of these exists yet**, so there is no command to run. **Start only after a recorded M2 pass**, step 7 of [Press the stop](press-the-stop.md), which attaches the LED and checks the witness sees one confirmed pulse.

Before the trial, choose the command id at the console and write it on the sheet. Start the witness recording before the confirmation press, and keep it recording without a gap until the read by that id has settled or the trial has ended.

The pass condition, frozen before the run: the reply is lost after dispatch; the owner reads the outcome by the **original command id**; nothing is resent; and the witness, recording without a gap over the whole trial, counts exactly one pulse. Any gap in the witness log makes the count inconclusive, whatever the read says.

## Verify

The pass marks, set before any run:

1. **Simulated.** Step 1 reads `unknown` twice, then `completed reported`, all under one receipt. Step 2's tests pass.
2. **M2b, when built, after a recorded M2 pass.** The witness, which the requester cannot read or write, records without a gap from before the confirmation press to the end of the trial, and counts exactly one pulse. The read by the original id settles the outcome, or leaves it "outcome unknown"; either way, nothing was resent. A gap makes the count inconclusive.

If the read cannot settle it, the trial stays "outcome unknown". Only a witness log with no gap can then say whether a pulse happened. For the stop and agent-loss tests that go with this one, follow [Press the stop](press-the-stop.md) and [Lose the agent](lose-the-agent.md).

## What a good and a bad run look like

| | After the reply is lost |
|---|---|
| Good (simulated) | `unknown`, then `unknown`, then `completed reported`, all with one receipt; the agent sent nothing again |
| Bad (described; not observed in any run) | The agent sends a new command to "make sure", and the witness counts two pulses. **Open the stop, unplug USB and stop.** Record the trial as failed |

## What can go wrong

| You see | Likely cause | Do this |
|---|---|---|
| The witness counts two pulses | A second command was sent, or the device acted twice on one id | **Stop: open the stop, unplug USB** |
| The witness counts a pulse with no matching admission | Something outside Neuromast drove the pin | **Stop: open the stop, unplug USB.** Record it with no cause assigned |
| The read stays `unknown` | The device has not reported, or the link is still down | Keep the output fenced and read again after recovery; never resend |
| The read answers `unknown` after the device rebooted, or after more than 8 later commands (scripted) | The device no longer holds the command | It stays unknown. Never resend; the owner decides whether to try again under a new command id |
| The witness log has a gap | The witness lost power or its link | The count is inconclusive. Report the uncovered time |
| `command_conflict` | The same id was used for another output | Choose a fresh id for a new command; do not reuse ids |

## Real run

No real run yet.

When there is one, this section gives the date, the board and its revision, who ran it, the command id, the outcome read back, what the witness counted and whether its log had a gap, each labelled real. It links the public-safe record under `examples/bench-sessions/records/`, reviewed from the session folder.

## What this does not show

- This is interface-level safety on a low-energy rig, not a safety-rated system.
- **A real lost reply.** Losing a reply after dispatch on the bench has no tool yet.
- **A pulse count in the simulator.** Step 1 shows journal states from the simulated node's report; no witness counts its pulse.
- **Deduplication after an eviction or a reboot.** The device cannot tell then whether it acted, so the command stays unknown.
- **The MCP layer against the real gateway.** Step 2's MCP test uses a stand-in gateway; step 1 uses the real gateway with the simulated node.
- **Any timing.** Pulse lengths and caps are scripted settings.

## Next

- [Story: Lost reply](../../examples/stories/lost-reply/README.md)
- [Guide: Recover from a lost link](../guides/recover-from-a-lost-link.md)
- [Recipe: Lose the agent and score what the device does next](lose-the-agent.md)
- [Reference: nm_observe](../reference/tools/nm_observe.md)

[All pages](../llms.txt)
