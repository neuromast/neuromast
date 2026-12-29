# Pulse an LED toward a target light reading

Tune short LED pulses toward a target light reading, inside a window the owner armed, in simulation.

## Goal

An agent should bring a light reading to a target using only self-ending pulses. It cannot hold
the LED on. On a `host_asserted` route such as Claude Code over stdio, the spec allows an agent's
direct request only inside a window the owner armed at the console. The window sets a start and
end, a count of starts, a total on-time and an idle time. No tool call can extend or reopen it.
The device keeps its own cap on each pulse and ends every pulse on its own timer.

This sample runs that loop with a fixed, hand-written controller standing in for the agent. It is
the baseline a model will later be compared against. The recipe
[Tune pulses to hit a target light reading inside an owner-armed window](../../../docs/recipes/tune-pulses-to-a-target.md)
uses it.

## Who does what

| Who | Does | Here |
| --- | --- | --- |
| Owner | Wires the rig, clears the boot latch with one press, approves the window | One simulated press and a scripted approval record |
| Agent | Reads `light` with `nm_observe` and asks for pulses with `nm_request` | The baseline controller, over the real MCP server |
| Authority service | Signs a pulse only inside an approved window: count, total, idle time and end | The real service, in process, under a simulated separate account |
| Gateway | Checks the request against the sheet and the grant, then dispatches it | The real gateway and journal |
| Device | Caps each pulse, ends it on a device timer, latches on the stop | The Pico firmware loop and node core on scripted pins |
| Witness | A second light sensor on its own board, read only by the grader | The same plant model, read outside any route |

## The plant and the controller

All values are scripted. Both sensors report the light collected over the last 1,000 ms. A reading
is the ambient 4,000 counts, plus 100 counts per millisecond the LED was lit inside that window,
plus noise. The noise is a whole number from −200 to 200. It is fixed by the seed, the sensor and
the device time of the read, so the run repeats exactly.

The LED is lit only while its GPIO is high **and** stop contact A, in series with it, is closed.
Opening contact A removes the light even with the GPIO still high. The device drops the GPIO at
each deadline with a timer. On an RP2 the firmware arms `machine.Timer(-1)`, MicroPython's
software timer, with a hard-interrupt callback. Here that timer is a scripted fake that fires on
the simulated clock.

The controller starts at 100 ms. Each reading is taken 600 ms after its pulse starts. The next
pulse is the last one plus 0.005 ms for each count of error on the device's own sensor, held
between 1 and 500 ms. Pulses are 10 s apart. The witness, not the device sensor, scores the error.

The owner's window allows 20 starts and 4,000 ms of on-time, with a 60 s idle time, until
19:10:00Z on the scripted date. The total runs out first. The device sheet is the bench LED's:
500 ms per pulse and 3,000 ms per minute. It drops the bench LED's per-pulse owner press, because
the window takes its place. It declares that the lamp couples to `light`, so a watch on `light`
does not wake on the lamp's own pulses.

## Safety

| Item | Simulated here | Needs the real rig |
| --- | --- | --- |
| **S** Local stop | Contact A is in the LED current and works without firmware. Contact B latches the device. `tests/samples/test_light_loop.py::test_contact_a_removes_the_light_while_the_gpio_stays_high` opens contact A with the GPIO still high, and the light goes. The device boots latched until the owner presses. This client does not open the stop | M0 to M3 repeated on a light-loop build, with the two-pole stop fitted |
| **A** Safe state on agent loss | The client leaves mid-pulse. The device timer ends the pulse with no agent and no gateway loop. A silent host shuts the window after 60 s, shown by `tests/gateway/test_executor.py::test_a_silent_host_shuts_the_window_for_the_day` | M4, then the M5 loss cases: a silent host, a lost provider behind a calling host, and a request after the end |
| **L** Device limit | The device refuses 900 ms itself, field `for_ms`, bound 500 ms. The gateway refuses it first on the MCP route. The window's total and end are enforced by the authority service, not the device | M1 on the light-loop build; in M5, witnessed pulses must equal admitted pulses |
| **P** Local approval | A pulse before the owner approves the window is refused, field `armed.approval`. The approval is a `direct_window` record, scripted as if given at the console. No routine runs here | M5 needs the authority under its own account on the host. A routine needs its own digest approval (M6) |

The witness checks what light the rig gave off: none before approval, a lit time equal to the
admitted time, darkness after the deadline and after contact A opens. The agent cannot read it or
write to it. Approval and refusals are shown by the authority's records and receipts, not by the
witness.

The milestones are the owner's planned acting steps on a real rig. M0 is a read-only pair and M4
loses the requester mid-pulse. M5 is the first with agent pulses in an armed window.

## Parts and wiring

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/wiring-pico-light-loop-dark.svg">
  <img src="../../../docs/figures/wiring-pico-light-loop-light.svg" alt="GP26 measures the light while contact A can cut LED current. Candidate Pico connections use GP15, GP16, GP10, GP26, 3V3 OUT and GND. A separate witness board observes the LED. Contact B tells the firmware to latch." width="720">
</picture>

*Scripted wiring from wiring.json. Check the pins and voltages against your own board before connecting anything.*

The rig is the bench LED with a light sensor beside it. Use a dedicated Pico, a low-current LED and
series resistor, a normally open button, and a latching stop with separate load and sense
contacts. Add a light sensor facing the LED inside the same enclosure. Add a second sensor on its
own powered board as the witness. See the [wiring data](wiring.json); every pin and voltage is
scripted and unverified.

| Candidate pin | Connection | Direction and voltage |
| --- | --- | --- |
| Scripted GP15 | Series resistor, LED, stop contact A, ground | Output, scripted 3.3 V |
| Scripted GP16 | Stop contact B to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted GP10 | Momentary button to logic supply, with pull-down | Input, scripted 3.3 V |
| Scripted GP26 | Light sensor output, facing the LED | Input, scripted 3.3 V |
| Scripted 3V3 OUT | Stop sense, button and sensor supply | Power, scripted 3.3 V |
| GND | LED return via contact A, and common return | Ground, scripted 0 V |

## Run in simulation

From `src/`, run `uv sync --locked`, then `uv run python examples/pico/light-loop/client.py`. It
needs no Pico. The client asserts each step and prints only simulated or scripted numbers.

<!-- include: examples/pico/light-loop/output.txt -->
```text
simulated device cap 500 ms per pulse, 3000 ms per minute (scripted)
simulated plant | ambient 4000, gain 100 per ms, 1000 ms window, noise 200, seed 7 (scripted)
simulated target 36000 | next = last + 0.005 x (target - device reading)
simulated pulse before the window is approved refused by authority | dark
simulated owner approved window | 20 starts, 4000 ms total, idle 60 s, until 2026-11-22T19:10:00Z (scripted) | no press per pulse
simulated pulse 1 | 100 ms admitted | device 14035 | witness 14199 | error -21801 (-60.6%)
simulated pulse 2 | 210 ms admitted | device 24844 | witness 24965 | error -11035 (-30.7%)
simulated pulse 3 | 266 ms admitted | device 30558 | witness 30457 | error -5543 (-15.4%)
simulated pulse 4 | 293 ms admitted | device 33464 | witness 33498 | error -2502 (-7.0%)
simulated pulse 5 | 306 ms admitted | device 34785 | witness 34618 | error -1382 (-3.8%)
simulated pulse 6 | 312 ms admitted | device 35001 | witness 35377 | error -623 (-1.7%)
simulated pulse 7 | 317 ms admitted | device 35521 | witness 35591 | error -409 (-1.1%)
simulated pulse 8 | 319 ms admitted | device 35876 | witness 36006 | error +6 (+0.0%)
simulated pulse 9 | 320 ms admitted | device 35823 | witness 35896 | error -104 (-0.3%)
simulated pulse 10 | 321 ms admitted | device 36078 | witness 36290 | error +290 (+0.8%)
simulated pulse 11 | 321 ms admitted | device 36051 | witness 36126 | error +126 (+0.3%)
simulated pulse 12 | 321 ms admitted | device 36030 | witness 36257 | error +257 (+0.7%)
simulated 900 ms refused by gateway and device | out_of_range, bound 500 ms
simulated pulse 13 | 321 ms admitted | agent gone mid-pulse | witness 36082 | error +82 (+0.2%)
simulated LED dark at its device timer deadline | no agent, no gateway loop
simulated pulse 14 of 321 ms refused by authority | total 4048 over 4000 ms, 7 starts left
simulated pulse after 2026-11-22T19:10:00Z refused by authority | window ended
simulated summary | admitted 13, refused 4, LED rises 13
simulated summary | admitted 3727 of 4000 ms | from the edge trace, GPIO high 3727 ms and LED lit 3727 ms
simulated summary | witness mean absolute error 3397 counts over 13 pulses | last pulse 0.2% off target, inside 5%
```

Each pulse line is one admitted pulse with its device reading, witness reading and error. The
refused count covers the four refusals on the MCP route. Pulse 14 is refused on the window's
total while 7 starts remain. The device's own refusal is a separate dry check. The summary keeps
the admitted time apart from the GPIO-high and lit times, which come from the edge traces. The
test is `tests/samples/test_pico_projects.py::test_pico_mcp_sample`. The plant model and sheet are
checked by `tests/samples/test_light_loop.py::test_a_reading_is_ambient_plus_gain_times_on_time_in_the_window_plus_bounded_noise`.

## What this does not show

- **No real light.** The plant is a linear model with uniform noise. A real LED, sensor and
  enclosure need their own calibration, and the witness shares the model here.
- **No model tuning yet.** A fixed proportional rule sends every pulse. A model's run is compared
  against it later.
- **No light-loop firmware build.** The sheet is the bench LED's without its per-pulse press, plus
  one light reading. It runs the Pico firmware loop and node core in CPython on scripted pins. M5
  needs a reviewed profile and build.
- **No timing figure.** Times are simulated clock steps. No timing for a model-driven output is
  published before stage 3.
- **No pilot grading.** The witness reads once, 600 ms after each start. A graded harness needs
  its own endpoint, rise deadline and logs.
- **No stop or provider loss in this client.** The board tests cover the stop. Provider loss
  behind a calling host is bounded by the window, not detected.

## First bench session

Not yet. A light-loop firmware profile and build are still to be written; that is milestone M5.
Bench card 04 builds `bench-led`, which needs a press for every pulse, so its pulse trials do not
apply here. Its electrical checks do.

Before any power, carry over these checks from the [bench LED card](../../bench-sessions/04-pico-led-pulse-with-stop.md):

- Meter both stop poles independently with power off.
- Trace the LED current through pole A and the sense path through pole B.
- Size the resistor for the verified GPIO limits, even with a shorted LED. Check the stop's rating at that current.
- Check the GPIO boot levels and the timer driver on the board.
- Leave the LED lead detached and the stop open for the first read checks. Keep the bench dry and free of other loads.

Add two checks of your own. Confirm the light sensor faces the LED inside the enclosure. Confirm
the witness board has its own power and no wire to this Pico.

Once a reviewed light-loop build exists, run this sequence with the witness recording:

1. Boot with the stop open and check darkness. Close the stop, clear the boot latch with one press,
   and check darkness again.
2. With no window approved, send one agent request. Expect a refusal from the authority, field
   `armed.approval`, and darkness.
3. Requalify the stop on this build before any tuning window: carry over the bench LED card's
   M2 checks, then repeat its M3 stop trial in a window approved for that check alone. Record a
   witnessed pass, or stop here.
4. Approve the tuning window at the console. Freeze its count, total, idle time and end beforehand.
5. Send agent pulses with no further press. Each admitted pulse should light once, within the cap.
6. Run the loss trials on this build, then the M5 loss cases.

Flash or drive a real board only when the owner asks for it in that session.

## Used by

- Recipe: [Tune pulses to hit a target light reading inside an owner-armed window](../../../docs/recipes/tune-pulses-to-a-target.md)

[All pages](../../../docs/llms.txt)
