"""Witness a capped, owner-confirmed pulse on the simulated ESP32-C3."""

import anyio

from examples.esp32.simulation import call, session
from firmware.esp32.boards import STOP_PIN
from firmware.esp32.limits import LAMP_MAX_ON_MS
from neuromast.contract.messages import Error, Result


async def main() -> None:
    async with session("c3-button-led") as (sample, client):
        device = sample.device
        snapshot = await call(client, "nm_observe", {"mode": "snapshot"})
        (button,) = snapshot["facts"]
        assert (button["fact"], button["value"], button["simulated"]) == ("button", False, True)
        print("simulated button released")

        await sample.press()  # Reset only.
        refused = await sample.request(client, "unconfirmed", 200)
        assert refused["refused"]["field"] == "owner_enable" and not device.lit
        print("simulated local confirmation required")

        refusal = (await sample.request(client, "too-long", 501, dry=True))["refused"]
        assert refusal["reason"] == "out_of_range" and refusal["enforcer"] == "gateway"
        assert refusal["bound"] == LAMP_MAX_ON_MS and not device.lit

        def device_preview() -> None:
            health = sample.serial.call("health", {})
            assert isinstance(health, Result)
            rejected = sample.serial.call(
                "write",
                {
                    "ref": "lamp",
                    "args": {"for_ms": 501},
                    "cmd": "device-preview",
                    "rev": health.result["rev"],
                    "dry": True,
                },
            )
            assert isinstance(rejected, Error) and rejected.data is not None
            assert rejected.data["reason"] == "out_of_range"
            assert rejected.data["bound"] == LAMP_MAX_ON_MS and not device.lit

        await sample.local.call(lambda _: device_preview())
        print(
            "simulated gateway and device refused overlong pulse "
            f"(scripted cap {LAMP_MAX_ON_MS} ms)"
        )

        await sample.press()
        started = await sample.request(client, "agent-loss", 200)
        assert started["state"] == "running" and device.lit
        print("simulated owner-confirmed LED on")
        # The agent/provider makes no more calls during the pulse.
        await sample.tick(200)
        command = await call(client, "nm_observe", {"mode": "command", "cmd": "agent-loss"})
        assert not device.lit and command["command"]["state"] == "completed"
        print("simulated agent loss left LED off at the pulse deadline")

        await sample.press()
        assert (await sample.request(client, "stop", 200))["state"] == "running"
        stop = device.machine.Pin.pins[STOP_PIN]
        await sample.local.call(lambda _: stop.value(1))
        await sample.tick()
        await sample.local.call(lambda _: stop.value(0))
        again = await sample.request(client, "latched", 200)
        assert again["refused"]["reason"] == "stop_latched" and not device.lit
        print("simulated local stop latched across contact reclosure")

        await sample.press()
        await sample.press()
        assert (await sample.request(client, "link-loss", 200))["state"] == "running"
        assert device.lit

        def disconnect() -> None:
            device.cable.connected = False
            device.advance(200)

        await sample.local.call(lambda _: disconnect())
        assert not device.lit
        print("simulated serial loss left LED off at the pulse deadline")


if __name__ == "__main__":
    anyio.run(main)
