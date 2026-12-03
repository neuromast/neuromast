# Run a board session

Rehearse the read path, then use an owner-run bench card to commission one physical board.

**Status.** The bench cards describe scripted procedures. The rehearsal needs only the locked environment. For a physical session, the owner is at the bench and operates the board and host. Any separately authorized pulse needs the card's supervision and witness plan. The agent can review the plan and read exported facts. The agent may never flash, pair by itself, reset a stop, sign a command or drive an output in this session.

## Rehearse the first read

From `src/`, run `uv sync --locked` and `uv run python examples/pico/enviro-monitor/client.py`. The client reads the simulated Pico through MCP and exercises a lost sensor.

Expected simulated output:

<!-- include: examples/pico/enviro-monitor/output.txt -->
```text
simulated temperature 21.5 Cel | <age> ms | <thing>/temperature
simulated humidity 56 %RH | <age> ms | <thing>/humidity
simulated pressure 101300 Pa | <age> ms | <thing>/pressure
simulated gas_resistance 16000 Ohm | <age> ms | <thing>/gas_resistance
simulated illuminance 123.25 lx | <age> ms | <thing>/illuminance
simulated illuminance unknown / no_response
simulated still fresh after the fault: temperature, humidity, pressure, gas_resistance
```

The final `unknown` follows a scripted fault. On the bench, if a reading drops out unexpectedly, stop and record the symptom before retrying. [Recover a reading](recover-from-a-lost-link.md#a-sensor-reading-went-unknown)

## Run in the card order

1. Pick a board from the [bench session cards](../../examples/bench-sessions/README.md). Start with the read-only Pico Enviro+ card, then the ESP32 room sensor and the Pico soil probe.
2. Confirm the board revision, pins, firmware image, recovery method and serial port. Review the printed install commands. The owner installs and pairs one board at a time.
3. Open the card's read-only route. Check the paired identity and manifest, then read a fresh fact and its producer. Use the card to check a known change and record the result.
4. Keep the LED sessions unloaded until the owner meets the card's conditions. Before any separately authorized pulse, verify a local series stop independent of the network, a device-enforced safe state on agent or provider loss, device-enforced limits and local approval of any agent-written routine. The owner runs only the reviewed signing route.

## Stop and record

If anything in the card's **Stop if** list happens, disconnect USB and stop. For a pulse trial, open the local series stop immediately as well. Record the reason and keep the rig safe before diagnosing it. A missing reply leaves the command outcome uncertain.

Use the [results sheet](../../examples/bench-sessions/record.md) to record the board, firmware and manifest, verified pins, owner checks, facts with units, receipt or journal cursor, and stop or loss evidence. Label observed numbers real and leave unperformed checks pending. Keep private records and keys at the bench. [Safety](../safety.md)

[All pages](../llms.txt)
