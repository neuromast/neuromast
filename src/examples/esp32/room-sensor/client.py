"""Read simulated chip temperature and a door contact over MCP."""

from typing import Any

import anyio

from examples.esp32.simulation import call, session
from firmware.esp32.boards import CONTACT_PIN
from neuromast.gateway.times import parse_iso


async def main() -> None:
    async with session("room-sensor") as (sample, client):
        result = await call(client, "nm_observe", {"mode": "snapshot"})
        facts: dict[str, dict[str, Any]] = {fact["fact"]: fact for fact in result["facts"]}
        assert set(facts) == {"temperature", "contact"}
        for ref, expected in (("temperature", 34.5), ("contact", "open")):
            fact = facts[ref]
            assert fact["value"] == expected and fact["kind"] == "measured"
            assert fact["simulated"] is True and fact["producer"] == f"{sample.thing}/{ref}"
            age_ms = sample.wall() - parse_iso(fact["observed"])
            assert 0 <= age_ms < 4000
        assert facts["temperature"]["unit"] == "Cel" and "unit" not in facts["contact"]
        print("simulated chip temperature: 34.5 Cel, age <masked>, from <thing>/temperature")
        print("simulated door contact: open, age <masked>, from <thing>/contact")

        switch = sample.device.machine.Pin.pins[CONTACT_PIN]
        await sample.local.call(lambda _: switch.value(0))
        await sample.tick(2000)
        result = await call(client, "nm_observe", {"mode": "snapshot"})
        closed = next(fact for fact in result["facts"] if fact["fact"] == "contact")
        assert closed["state"] == "fresh" and closed["value"] == "closed", closed
        print("simulated door contact: closed")

        await sample.local.call(lambda _: setattr(switch, "read_fault", True))
        await sample.tick(2000)
        missing = await call(client, "nm_observe", {"mode": "snapshot"})
        failed = next(fact for fact in missing["facts"] if fact["fact"] == "contact")
        assert failed["state"] == "unknown" and failed["why"] == "no_response"
        assert failed["last_valid"]["value"] == "closed"
        print("simulated door contact: unknown (no_response), last closed state retained")


if __name__ == "__main__":
    anyio.run(main)
