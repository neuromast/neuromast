"""Witness the simulated CyberBrick core button, dim light and local stop."""

import anyio

from examples.esp32.simulation import call, session
from firmware.esp32.limits import PIXEL_GREEN


async def main() -> None:
    async with session("cyberbrick-core") as (sample, client):
        device = sample.device
        before = await call(client, "nm_observe", {"mode": "snapshot"})
        (released,) = before["facts"]
        assert (released["fact"], released["value"], released["simulated"]) == (
            "button",
            False,
            True,
        )
        button = device.machine.Pin.pins[device.button]
        await sample.local.call(lambda _: button.value(0))
        await sample.tick()
        after = await call(client, "nm_observe", {"mode": "snapshot"})
        assert after["facts"][0]["value"] is True
        await sample.local.call(lambda _: button.value(1))
        await sample.tick()
        print("simulated onboard button changed from released to pressed")

        await sample.press()  # Reset only.
        await sample.press()  # Confirm one pulse.
        started = await sample.request(client, "dim", 200)
        assert started["state"] == "running" and device.pixels.rgb == (0, PIXEL_GREEN, 0)
        print(f"simulated onboard light at scripted green code {PIXEL_GREEN}/255")
        await sample.tick(200)
        assert not device.lit
        print("simulated onboard light black at the pulse deadline")

        await sample.press()
        assert (await sample.request(client, "stop-test", 200))["state"] == "running"
        await sample.local.call(lambda _: device.press())
        await sample.tick()
        there = await call(client, "nm_observe", {"mode": "command", "cmd": "stop-test"})
        assert there["command"]["state"] == "cancelled" and not device.lit
        later = await sample.request(client, "latched", 200)
        assert later["refused"]["reason"] == "stop_latched"
        print("simulated onboard stop blacked the pixel and latched")


if __name__ == "__main__":
    anyio.run(main)
