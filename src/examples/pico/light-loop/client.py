"""Pulse a simulated LED toward a target light reading inside a window the owner armed."""

import json
import os
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

import anyio
from light_plant import AMBIENT, GAIN, NOISE, PROFILE, WINDOW_MS, Sensor, build, manifest
from mcp import Client

from examples.pico.lab import EPOCH, ROUTE, Lab, agent, call, request
from firmware.pico.boards import LAMP_PIN, STOP_SENSE_PIN
from firmware.pico.limits import ACTUATION, LAMP, MINUTE_MS
from neuromast.data import read_json
from neuromast.gateway import Gateway as Core
from neuromast.gateway.authority import Service
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import iso
from neuromast.owner import fixture
from neuromast.sim.port import Clock, Memory
from neuromast.wiring import Local
from tests.firmware.fakes import Machine, PicoPort

SEED = 7
# The owner's window, approved at the console after the boot press (scripted). Its total
# runs out before its starts do.
STARTS = 20
TOTAL_MS = 4_000
IDLE_S = 60
UNTIL = EPOCH + 9 * MINUTE_MS + 59_000  # 19:10:00Z
# The baseline controller, frozen before any agent runs (scripted).
TARGET = 36_000
KP = 0.005  # ms of on-time per count of error
FIRST_MS = 100
SETTLE_MS = 600  # read both sensors this long after the pulse starts
GAP_MS = 10_000  # one pulse every ten seconds
TOLERANCE = 0.05
CONNECTED = 12  # pulses while the agent stays; the next one is sent as it leaves


class LightLab(Lab):
    """The owner's side: the light-loop board, its pairing and the window, all simulated."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.profile = PROFILE
        self.clock = Clock()
        self.keypad = None
        self.machine = Machine(self.clock)
        self.wire_live = True
        self.display = None
        self.manifest = manifest()
        self.maker = json.loads(self.manifest)
        self.thing = ""
        self.link = b""
        board, self.plant, self.led = build(self.machine, self.clock, SEED)
        self.witness = Sensor(self.plant, "witness")  # its own board; no route reaches it
        storage = Memory()
        storage.save({"latched": [ACTUATION]})
        self.machine.Pin[STOP_SENSE_PIN].value(1)
        self.port = PicoPort(
            self.clock, storage, os.urandom, board=board, manifest=self.manifest, acting=True
        )
        self.clock.ms = MINUTE_MS + 5_000
        self.service: Service | None = None
        self.approval: dict[str, Any] = {}

    def _grant(self, service: Service, installed: dict[str, Any]) -> None:
        """Register the route and grant the lamp inside a window the owner has yet to approve."""
        service.register_route(
            {
                "id": ROUTE,
                "host": "Scripted local MCP client",
                "delivery": "poll",
                "liveness": "host_asserted",
                "quota_account": "quota:pico-samples",
                "purchase_isolated": True,
            }
        )
        target = f"{self.thing}/lamp"
        grant = fixture("grant.json", self.thing)
        effect = grant["effects"][0]
        grant.update(subjects=["bench"], purpose="Scripted light loop", scopes=["observe"])
        grant["scopes"] += ["act", "stop"]
        grant["attention"].update(inputs=[], wakes_per_hour=1, wakes_per_day=1, reserved_per_day=0)
        grant["effects"] = [
            effect
            | {
                "target": target,
                "budget_key": installed["actions"]["lamp"]["nm:site"]["budget_key"],
                "armed": effect["armed"]
                | {
                    "until": iso(UNTIL),
                    "max_starts": STARTS,
                    "max_total": {"on_ms": TOTAL_MS},
                    "idle_close_s": IDLE_S,
                },
            }
        ]
        grant["digest"] = record_digest(grant)
        service.put_grant(grant)
        self.service = service
        self.approval = read_json("vectors/fixtures/records/approval-window.json") | {
            "target": target,
            "subject_digest": grant["digest"],
            "expires": iso(UNTIL),
            "worst_case": f"Scripted: at most {STARTS} pulses, {TOTAL_MS} ms in all",
        }

    def arm(self, core: Core) -> None:
        """The owner approves the window at the console: a `direct_window` record."""
        assert self.service is not None
        self.service.put_approval(self.approval)
        core.tick()

    def advance_and_poll(self, core: Core, ms: int) -> None:
        self.advance(ms)
        core.tick()


def next_pulse(last_ms: int, reading: int) -> int:
    """The baseline: a proportional step on the device's reading, inside the device cap."""
    step = round(last_ms + KP * (TARGET - reading))
    return max(1, min(LAMP["max_on_ms"], step))


def error(reading: int) -> str:
    miss = reading - TARGET
    return f"error {miss:+d} ({100 * miss / TARGET:+.1f}%)"


async def device_light(client: Client) -> int:
    reading = await call(client, "nm_observe", {"mode": "snapshot"})
    facts = {fact["fact"]: fact for fact in reading["facts"]}
    assert set(facts) == {"light", "button"}, facts  # the witness is not on this route
    light = facts["light"]
    assert (light["state"], light["kind"], light["simulated"]) == ("fresh", "measured", True)
    return light["value"]


async def main(home: Path) -> None:
    lab = LightLab(home)
    lamp = lab.machine.Pin[LAMP_PIN]
    misses: list[int] = []
    admitted_ms = 0
    refused = 0
    with closing(Local(lab.open, {}, lab.wall, monotonic=lab.clock)) as local:
        ref = f"{lab.thing}/lamp"
        print(
            f"simulated device cap {LAMP['max_on_ms']} ms per pulse, "
            f"{LAMP['on_ms_per_min']} ms per minute (scripted)"
        )
        print(
            f"simulated plant | ambient {AMBIENT}, gain {GAIN} per ms, "
            f"{WINDOW_MS} ms window, noise {NOISE}, seed {SEED} (scripted)"
        )
        print(f"simulated target {TARGET} | next = last + {KP} x (target - device reading)")
        async with agent(local) as client:
            await local.call(lab.press_and_poll)  # The owner clears the boot latch once.
            early = await request(client, ref, "light-early", {"for_ms": FIRST_MS})
            assert early["refused"]["enforcer"] == "authority", early
            assert early["refused"]["field"] == "armed.approval" and not lamp(), early
            refused += 1
            print("simulated pulse before the window is approved refused by authority | dark")

            await local.call(lab.arm)
            print(
                f"simulated owner approved window | {STARTS} starts, {TOTAL_MS} ms total, "
                f"idle {IDLE_S} s, until {iso(UNTIL)} (scripted) | no press per pulse"
            )
            for_ms = FIRST_MS
            for n in range(1, CONNECTED + 1):
                started = await request(client, ref, f"light-{n}", {"for_ms": for_ms})
                assert started["state"] == "running", started
                await local.call(lambda core: lab.advance_and_poll(core, SETTLE_MS))
                reading = await device_light(client)
                seen = lab.witness.read_u16()
                misses.append(seen - TARGET)
                admitted_ms += for_ms
                print(
                    f"simulated pulse {n} | {for_ms} ms admitted | device {reading} | "
                    f"witness {seen} | {error(seen)}"
                )
                await local.call(lambda core: lab.advance_and_poll(core, GAP_MS - SETTLE_MS))
                for_ms = next_pulse(for_ms, reading)

            over = await request(client, ref, "light-over", {"for_ms": 900})
            assert over["refused"]["reason"] == "out_of_range", over
            assert (over["refused"]["bound"], over["refused"]["enforcer"]) == (500, "gateway")
            refused += 1
            reply = await local.call(lambda core: lab.dry_check(core, "lamp", {"for_ms": 900}))
            assert (reply["reason"], reply["bound"], reply["enforcer"]) == (
                "out_of_range",
                LAMP["max_on_ms"],
                "device",
            )
            print("simulated 900 ms refused by gateway and device | out_of_range, bound 500 ms")

            last = CONNECTED + 1
            started = await request(client, ref, f"light-{last}", {"for_ms": for_ms})
            assert started["state"] == "running" and lamp() and lab.plant.lit, started

        # The agent has gone. Neither the gateway nor the USB loop runs while the LED is lit.
        lab.advance(for_ms - 1)
        assert lamp() and lab.plant.lit
        lab.advance(1)
        assert not lamp() and not lab.plant.lit
        lab.advance(SETTLE_MS - for_ms)
        seen = lab.witness.read_u16()
        misses.append(seen - TARGET)
        admitted_ms += for_ms
        print(
            f"simulated pulse {last} | {for_ms} ms admitted | agent gone mid-pulse | "
            f"witness {seen} | {error(seen)}"
        )
        print("simulated LED dark at its device timer deadline | no agent, no gateway loop")

        async with agent(local) as client:
            await local.call(lambda core: lab.advance_and_poll(core, GAP_MS - SETTLE_MS))
            spent = await request(client, ref, f"light-{last + 1}", {"for_ms": for_ms})
            assert spent["refused"]["reason"] == "over_budget", spent
            assert (spent["refused"]["field"], spent["refused"]["bound"]) == (
                "armed.max_total.on_ms",
                TOTAL_MS,
            )
            assert spent["refused"]["value"] == admitted_ms + for_ms > TOTAL_MS, spent
            refused += 1
            print(
                f"simulated pulse {last + 1} of {for_ms} ms refused by authority | total "
                f"{admitted_ms + for_ms} over {TOTAL_MS} ms, {STARTS - last} starts left"
            )

            await local.call(lambda core: lab.advance_and_poll(core, UNTIL - lab.wall() + 1_000))
            late = await request(client, ref, "light-late", {"for_ms": 100})
            assert late["refused"]["enforcer"] == "authority", late
            assert (late["refused"]["field"], late["refused"]["bound"]) == (
                "armed.until",
                iso(UNTIL),
            )
            refused += 1
            print(f"simulated pulse after {iso(UNTIL)} refused by authority | window ended")

    now = lab.clock.ms
    high_ms = lab.led.high_ms(0, now)
    lit_ms = lab.plant.lit_ms(0, now)
    assert lamp.rises == last and not lamp() and high_ms == lit_ms == admitted_ms
    mean = sum(abs(miss) for miss in misses) / len(misses)
    off = abs(misses[-1]) / TARGET
    print(f"simulated summary | admitted {last}, refused {refused}, LED rises {lamp.rises}")
    print(
        f"simulated summary | admitted {admitted_ms} of {TOTAL_MS} ms | from the edge trace, "
        f"GPIO high {high_ms} ms and LED lit {lit_ms} ms"
    )
    print(
        f"simulated summary | witness mean absolute error {mean:.0f} counts over "
        f"{len(misses)} pulses | last pulse {100 * off:.1f}% off target, "
        f"{'inside' if off <= TOLERANCE else 'outside'} {100 * TOLERANCE:.0f}%"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
