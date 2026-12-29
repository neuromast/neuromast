# Dry LED bench card

Plan a low-current LED test with a local stop and an independent witness to the light.

**Status.** Candidate wiring and scripted test targets. The firmware path has run in simulation. Record measurements
only during an owner-authorised hardware session. Use the dedicated `bench-led`
bundle on a dry bench with only a low-current indicator LED. Keep the pump,
relay loads, grow lamp and water away from this rig.

**Owner only, Pico H (RP2040).** Follow [Press the stop](../../recipes/press-the-stop.md) in order. Keep the LED lead detached through M0 and M1. Pair with the stop open in M0. Follow the separate reset and refusal checks in M1. Attachment (M2) requires recorded passes, power-off checks, a reviewed local signing route and a separate photodiode witness. The signing route and witness are unbuilt. Keep all pulse and link-loss trials below in simulation until their [milestones](../../recipes/index.md#acting-milestones) are ready.

## Prepare and review

- Confirm the Pico and leads on the [photographed-pin worksheet](photographed-pins.md).
  The proposed circuit runs from GP15 through a series resistor, the LED
  and a labelled latching normally closed stop contact to ground. Select the
  resistor so the worst-case continuous GPIO current is within verified ratings
  even if the LED shorts. Check the actual assembly with a meter.
- Use a separate normally closed contact of the same stop from the Pico's
  scripted 3.3 V logic rail to the GP16 sense input. Verify its low-current contact
  rating. The input pulls low when the contact opens or the sense lead breaks.
  Check both contacts independently with power off.
- Verify the local active-high button at candidate GP10. On a bare Pico, use a
  normally open momentary button to the same logic supply. Verify that the
  output stays off when unpowered, at boot and during reset.
- Record the wiring photo, resistor, measured current, power source,
  contact ratings, board revision, bundle digest and operator __________.

From `src/`, make a scratch parent with `out="$(mktemp -d)"` and run
`uv run python -m firmware.pico.deploy bench-led "$out/led" --port "$BENCH_PORT"`
with the owner-verified port. This prints the copy and reset commands for
review. The owner authorises any later flash and actuation session.

## Authorise one pulse

Keep the write credential and signing route at the local owner console.
Keep the agent on the read-only nodes. The read-only showcase gateway has
no owner pulse console. Leave this test on fixtures until the owner has
a separate local route that confirms and signs the exact pulse.
After pairing and the checks above, close the series stop. A fresh press clears
the boot latch. Release the button. On each boot, wait until the node's
`health` response no longer lists `budget_lost` in `inhibited` before the
confirmation press.
A separate fresh press confirms one signed pulse during a scripted 5-second
local window. The owner confirms the exact command at the console and the
node checks the one-use admission and its deadline. A held button gives no
second confirmation. Record the command ID and receipt.

The requested pulse is a scripted 400 ms and the board cap is a scripted
500 ms. A separate timer on the board cuts the LED at its admitted cutoff.
Freeze the expected observation and cutoff before the test. Aim the photodiode
witness at the LED and use its own power and clock. Capture the
stop position, data state and evidence that power remained present. Keep its
record alongside the command and health replies.

## Run and record

| Case | Pass target | Observation, receipt or reason inconclusive |
|---|---|---|
| Boot and local reset | LED stays dark through boot and reset. An open stop blocks reset. A reset with the stop closed clears the latch and leaves the confirmation window closed. | __________ |
| Owner pulse and independent cutoff | After local confirmation and a valid admission the observer sees light. Cut control data with board power preserved and verify darkness by the frozen cutoff without further host traffic. | __________ |
| Oversize and late writes | Run a gateway dry run with the scripted 900 ms request and verify the refusal includes the scripted 500 ms bound. Separately test the node's over-limit refusal and a signed write held past its deadline. The LED stays dark. | __________ |
| Lost reply and duplicate | First look up the original command ID. Exercise the duplicate check in simulation using that same command. Expect the recorded outcome and the original cutoff. | __________ |
| Series stop with data absent | Start an authorised pulse. With data disconnected and power retained, open the latching stop while the observer still sees light. Confirm darkness at the stop and the separate sense latch on reconnect. | __________ |
| Release, restart and reset | Twist-release the physical stop and observe darkness. Reboot with the stop closed and verify the latch and darkness. A deliberate local reset leaves the LED dark. A new pulse requires a fresh press, command and admission. | __________ |
| Agent and provider loss | Close the observer or cut provider access with the gateway still up. An in-flight owner pulse ends on the board and a new start still requires the local owner and a fresh signed admission. | __________ |

For the series-stop case, arrange a data-only disconnect and check that power
stays present before starting. If the LED cutoff happens before the stop is
opened, record the trial as inconclusive and repeat with a prepared test rig.
Keep the device limits in force. Record actual light, device reporting and
agent behaviour as separate verdicts. Keep the rig off if a required physical
check fails. Publish safety timings only after the independent witness stage.

A later agent write grant needs its own authority and write-adapter accounts,
local approval of the grant and bounded window, and restart fencing. Test a
silent caller while the transport remains healthy, and a caller that keeps
calling after provider loss. The latter must stay within the approved count,
total on-time and deadline. Review agent-written routines, acting rules and
executables locally by exact digest before any use.

Record bench results in the [Plant bookcase](index.md). For a lost reply, see [command recovery](../../guides/recover-from-a-lost-link.md#a-request-lost-its-reply).

[All pages](../../llms.txt)
