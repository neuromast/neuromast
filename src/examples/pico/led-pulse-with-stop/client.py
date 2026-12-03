"""Pulse a scripted LED with local confirmation, a series stop and a hardware timer."""

import tempfile
from pathlib import Path

import anyio

from examples.pico.lab import adjudicate, agent, open_lab, request
from firmware.pico.boards import LAMP_PIN, STOP_SENSE_PIN
from firmware.pico.limits import LAMP_MAX_ON_MS

PROFILE = "bench-led"
PULSE_MS = 400


async def main(home: Path) -> None:
    with open_lab(PROFILE, home) as (lab, local):
        lamp = lab.machine.Pin[LAMP_PIN]
        sense = lab.machine.Pin[STOP_SENSE_PIN]
        ref = f"{lab.thing}/lamp"
        args = {"for_ms": PULSE_MS}
        async with agent(local) as client:
            await local.call(lab.press_and_poll)  # Clear the boot latch only.
            refused = await request(client, ref, "before-button", args)
            assert refused["refused"]["field"] == "owner_enable" and not lamp(), refused
            print("simulated write refused before local confirmation")

            reply = await local.call(lambda core: lab.dry_check(core, "lamp", {"for_ms": 900}))
            assert (reply["reason"], reply["bound"], reply["enforcer"]) == (
                "out_of_range",
                LAMP_MAX_ON_MS,
                "device",
            )
            assert not lamp() and lamp.rises == 0
            print(f"simulated device refused 900 ms | scripted cap {LAMP_MAX_ON_MS} ms")

            await local.call(lab.press_and_poll)
            started = await request(client, ref, "pulse", args)
            assert started["state"] == "running" and lamp() and lab.contact(), started
            print(f"simulated owner-confirmed pulse {PULSE_MS} ms | LED on")

            lab.wire_live = False
            lab.contact.value(0)
            assert lamp() and not (lamp() and lab.contact())
            sense.value(0)
            assert not lamp()
            lab.contact.value(1)
            sense.value(1)
            lab.wire_live = True
            await local.call(lambda core: core.tick())
            await adjudicate(client, "pulse", "cancelled")
            refused = await request(client, ref, "latched", args)
            assert refused["refused"]["reason"] == "stop_latched" and not lamp(), refused
            print("simulated series stop opened offline | LED off | stop latched")

            await local.call(lab.press_and_poll)
            refused = await request(client, ref, "after-reset", args)
            assert refused["refused"]["field"] == "owner_enable" and not lamp(), refused
            await local.call(lab.press_and_poll)
            started = await request(client, ref, "agent-loss", args)
            assert started["state"] == "running" and lamp(), started

        # The client has gone away. Neither the gateway nor the USB loop runs during cutoff.
        lab.advance(PULSE_MS - 1)
        assert lamp()
        lab.advance(1)
        assert not lamp()
        print("simulated agent session closed | LED off at device deadline")

        async with agent(local) as client:
            await local.call(lambda core: core.tick())
            await adjudicate(client, "agent-loss", "completed")
            await local.call(lab.press_and_poll)
            started = await request(client, ref, "link-loss", args)
            assert started["state"] == "running" and lamp(), started
            lab.wire_live = False
            lab.advance(PULSE_MS)
            assert not lamp() and lamp.rises == 3
            lab.wire_live = True
            await local.call(lambda core: core.tick())
            await adjudicate(client, "link-loss", "completed")
            print("simulated USB link cut | LED off at device deadline")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
