"""Show a locally confirmed fixed message and test the display cutoff."""

import tempfile
from pathlib import Path

import anyio

from examples.pico.lab import adjudicate, agent, open_lab, request
from firmware.pico.boards import STOP_SENSE_PIN
from firmware.pico.limits import OLED_MAX_ON_MS, OLED_MIN_GAP_MS

PROFILE = "oled-notice"
SHOW_MS = 1_000


async def main(home: Path) -> None:
    with open_lab(PROFILE, home) as (lab, local):
        ref = f"{lab.thing}/oled"
        args = {"msg": "probe_out", "for_ms": SHOW_MS}
        async with agent(local) as client:
            await local.call(lab.press_and_poll)
            unconfirmed = await request(client, ref, "unconfirmed", args)
            display = lab.display
            assert display is not None and not display.visible
            assert unconfirmed["refused"]["field"] == "owner_enable" and display.panel.inits == 0
            print("simulated notice refused before local confirmation")

            invalid = await local.call(
                lambda core: lab.dry_check(
                    core, "oled", {"msg": "arbitrary_text", "for_ms": SHOW_MS}
                )
            )
            assert invalid["reason"] == "out_of_range" and invalid["field"] == "msg"
            too_long = await local.call(
                lambda core: lab.dry_check(
                    core, "oled", {"msg": "probe_out", "for_ms": OLED_MAX_ON_MS + 1}
                )
            )
            assert too_long["field"] == "for_ms" and too_long["bound"] == OLED_MAX_ON_MS
            print(f"simulated device refused free text and durations over {OLED_MAX_ON_MS} ms")

            await local.call(lab.press_and_poll)
            started = await request(client, ref, "notice", args)
            assert started["state"] == "running", started
            assert display.visible == "Check probe"
            print(f"simulated OLED displays {display.visible!r} for up to {SHOW_MS} ms")

        lab.wire_live = False
        lab.advance(SHOW_MS - 1)
        assert display.visible
        lab.advance(1)
        assert not display.visible
        lab.wire_live = True
        print("simulated agent and USB lost | OLED blank at device deadline")

        async with agent(local) as client:
            await local.call(lambda core: core.tick())
            await adjudicate(client, "notice", "completed")
            await local.call(lab.press_and_poll)
            early = await request(client, ref, "too-soon", args)
            assert early["refused"]["field"] == "notice_ready" and not display.visible, early
            print(f"simulated device refused another notice inside {OLED_MIN_GAP_MS} ms gap")

            lab.advance(OLED_MIN_GAP_MS)
            await local.call(lab.press_and_poll)
            restarted = await request(client, ref, "notice-again", args)
            assert restarted["state"] == "running" and display.visible, restarted
            lab.wire_live = False
            lab.contact.value(0)
            assert display.gate() and not display.visible
            lab.machine.Pin[STOP_SENSE_PIN].value(0)
            assert not display.gate() and not display.visible
            lab.wire_live = True
            await local.call(lambda core: core.tick())
            await adjudicate(client, "notice-again", "cancelled")
            refused = await request(client, ref, "latched", args)
            assert refused["refused"]["reason"] == "stop_latched" and not display.visible
            print("simulated local stop opened offline | OLED blank | stop latched")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
