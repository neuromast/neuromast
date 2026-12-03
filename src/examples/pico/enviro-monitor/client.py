"""Read the room on the Enviro+ profile, silence the light sensor, check the rest stay fresh."""

import tempfile
from pathlib import Path

import anyio

from examples.pico.lab import age, call, connect

PROFILE = "enviro-plus"
EXPECTED = {
    "temperature": (21.5, "Cel"),
    "humidity": (56.0, "%RH"),
    "pressure": (101_300.0, "Pa"),
    "gas_resistance": (16_000.0, "Ohm"),
    "illuminance": (123.25, "lx"),
}


async def main(home: Path) -> None:
    async with connect(PROFILE, home) as (lab, local, client):
        card = await call(client, "nm_describe", {})
        assert card["scopes"] == ["observe"]
        reading = await call(client, "nm_observe", {"mode": "snapshot"})
        facts = {fact["fact"]: fact for fact in reading["facts"]}
        for name, (value, unit) in EXPECTED.items():
            fact = facts[name]
            assert (fact["value"], fact["unit"], fact["state"]) == (value, unit, "fresh")
            assert fact["kind"] == "measured" and fact["simulated"] is True
            assert fact["producer"] == f"{lab.thing}/{name}"
            print(f"simulated {name} {value:g} {unit} | {age(fact, lab)} | <thing>/{name}")

        def unplug() -> None:
            lab.enviro.light_fault = True
            lab.advance(2_000)

        await local.call(lambda core: (unplug(), core.tick()))
        reading = await call(client, "nm_observe", {"mode": "snapshot"})
        after = {fact["fact"]: fact for fact in reading["facts"]}
        light = after["illuminance"]
        assert (light["state"], light["why"], light["value"]) == ("unknown", "no_response", None)
        assert light["last_valid"]["value"] == EXPECTED["illuminance"][0]
        assert not lab.machine.Pin.outputs
        print(f"simulated illuminance {light['state']} / {light['why']}")
        others = [name for name in EXPECTED if name != "illuminance"]
        for name in others:
            fact, (value, unit) = after[name], EXPECTED[name]
            assert (fact["value"], fact["unit"], fact["state"]) == (value, unit, "fresh")
            assert fact["observed"] > facts[name]["observed"], f"{name} was not read again"
        print(f"simulated still fresh after the fault: {', '.join(others)}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        anyio.run(main, Path(folder))
