"""Observe the keypad and run fixed, owner-confirmed patterns on scripted lights."""

import tempfile
from pathlib import Path

import anyio

from examples.pico.lab import adjudicate, agent, call, open_lab, request
from firmware.pico.keypad import KEYPAD_BUTTONS, KEYPAD_STOP
from firmware.pico.limits import KEYPAD_MAX_ON_MS, KEYPAD_MIN_GAP_MS

PROFILE = "keypad-status-board"


async def main(home: Path) -> None:
    with open_lab(PROFILE, home) as (lab, local):
        keypad = lab.keypad
        assert keypad is not None
        ref = f"{lab.thing}/pads"
        args = {"msg": "ready", "for_ms": KEYPAD_MAX_ON_MS}
        async with agent(local) as client:
            await local.call(lab.press_and_poll)  # Reset the boot latch.
            keypad.keys.pressed = (1 << 3) | (1 << 12)
            await local.call(lambda core: core.tick())
            result = await call(client, "nm_observe", {"mode": "snapshot"})
            facts = {fact["fact"]: fact for fact in result["facts"]}
            assert set(facts) == set(KEYPAD_BUTTONS), facts
            assert {name for name, fact in facts.items() if fact["value"]} == {
                "button_03",
                "button_12",
            }
            assert all(
                fact["simulated"]
                and fact["kind"] == "measured"
                and fact["producer"] == f"{lab.thing}/{name}"
                for name, fact in facts.items()
            )
            print("simulated 16 button facts | button_03 and button_12 pressed")

            unconfirmed = await request(client, ref, "unconfirmed", args)
            assert unconfirmed["refused"]["field"] == "owner_enable" and not keypad.lights.lit
            print("simulated light request refused before local confirmation")

            too_long = await local.call(
                lambda core: lab.dry_check(core, "pads", args | {"for_ms": KEYPAD_MAX_ON_MS + 1})
            )
            assert (too_long["field"], too_long["bound"]) == ("for_ms", KEYPAD_MAX_ON_MS)
            assert not keypad.lights.lit
            print(f"simulated device refuses a duration over {KEYPAD_MAX_ON_MS} ms")

            await local.call(lab.press_and_poll)
            started = await request(client, ref, "agent-loss", args)
            assert started["state"] == "running" and keypad.lights.lit == {0, 1}, started
            print("simulated ready lights pads 0 and 1 after local confirmation")

        # No agent session, with the device link still connected.
        lab.advance(KEYPAD_MAX_ON_MS)
        assert not keypad.lights.lit and lab.wire_live
        print("simulated agent disconnected | all lights dark at device deadline")

        lab.advance(KEYPAD_MIN_GAP_MS)
        async with agent(local) as client:
            await local.call(lambda core: core.tick())
            await adjudicate(client, "agent-loss", "completed")
            await local.call(lab.press_and_poll)
            started = await request(client, ref, "link-loss", args | {"msg": "check"})
            assert started["state"] == "running" and keypad.lights.lit == {4, 5}, started
            lab.wire_live = False
            lab.advance(KEYPAD_MAX_ON_MS)
            assert not keypad.lights.lit
            lab.wire_live = True
            print("simulated USB disconnected | all lights dark at device deadline")

        # Start a new minute so the stop exercise has a device allowance.
        lab.advance(60_000)
        async with agent(local) as client:
            await local.call(lambda core: core.tick())
            await adjudicate(client, "link-loss", "completed")
            await local.call(lab.press_and_poll)
            started = await request(client, ref, "pad-stop", args)
            assert started["state"] == "running", started
            lab.wire_live = False
            keypad.keys.pressed |= 1 << KEYPAD_STOP
            lab.port.firmware.step()
            assert not keypad.lights.lit
            keypad.keys.pressed &= ~(1 << KEYPAD_STOP)
            lab.port.firmware.step()
            lab.wire_live = True
            await local.call(lambda core: core.tick())
            await adjudicate(client, "pad-stop", "cancelled")
            blocked = await request(client, ref, "latched", args)
            assert blocked["refused"]["reason"] == "stop_latched" and not keypad.lights.lit
            print("simulated stop pad pressed offline | all lights dark | release leaves latch set")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
