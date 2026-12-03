# Local bookcase gateway and watch

Pair the simulated bookcase sensors, commission the reference probe, recover notices and read the morning summary.

**Status.** Rehearse in simulation. The live steps are scripted for an owner session. Keep the pump disconnected and water by hand. Keep the lamp on the owner's local switch and timer.

## Rehearse without hardware

From `src/`, run the simulated recipe in [testing the watch](../../../examples/plant-bookcase/README.md). Two simulated Pico nodes use local pseudo-terminals. A second simulated reader recovers the missed note after restart.

## Owner commissioning sequence

Use these commands only during the owner's authorised commissioning session. Start with the PicoBricks read-only bundle for the actual carrier and the Enviro+ room bundle. Check each selected serial terminal, its bundle manifest and its firmware digest. Keep the gateway stopped and open the pairing window on the selected board with its physical pairing control. The owner command pairs only a device whose probe matches the approved bundle. It keeps the pairing secret in the local authority records.

1. Set the private home with `export NEUROMAST_BOOKCASE_HOME="$HOME/.neuromast/plant-bookcase"`.
2. Pair the plant node with `uv run python -m neuromast.bookcase.owner pair reference-pot "$PLANT_TTY" "$PLANT_BUNDLE"`.
3. Pair the room node with `uv run python -m neuromast.bookcase.owner pair shelf-room "$ROOM_TTY" "$ROOM_BUNDLE"`.
4. Provision discovery and readers with `uv run python -m neuromast.bookcase.owner init --port '/dev/cu.usbmodem*'`.

The serial pattern is a Mac example. Use the actual USB serial candidates on the host. Discovery follows paired identity across terminal changes within the selected patterns. `init` issues the observe-only credentials `read.token` and `reader.token`. Keep authority records and serial access under the owner account. Use `--purchase-isolated` only after the owner has isolated both local routes from purchases. Without that attestation the fault and dryness notices stay in the local journal as summaries. Keep the Mac powered and awake during acquisition.

For a Claude Code stdio session, use this command as the local MCP server entry. Include the bookcase home in that process's environment.

`uv run neuromast serve --gateway neuromast.bookcase.gateway:factory --no-channel --token-file "$NEUROMAST_BOOKCASE_HOME/read.token"`

For polling, add the scripted loopback setting `--http 127.0.0.1:8765` to the serve command. Leave the server running. Run only one gateway per bookcase home. To serve both observe-only credentials from that one gateway, repeat `--token-file`, once with `read.token` and once with `reader.token`. Each reader then polls with its own token and keeps its own inbox. The journal preserves the occurrence while the server is restarted.

## Commission or replace the reference probe

Stop the gateway and use the same bookcase home. Place the reference probe in the dry sample of the potting medium and run `uv run python -m neuromast.bookcase.owner calibrate-point dry`. Move it to the moist reference and run `uv run python -m neuromast.bookcase.owner calibrate-point moist`. Each command collects repeated readings from the paired plant node. If the fit separates the references, `uv run python -m neuromast.bookcase.owner calibrate-commit --dry-above "$DRY_RAW_THRESHOLD"` records the fit and pins the dry watch to it. Set `DRY_RAW_THRESHOLD` to the owner's chosen raw threshold for this probe. Start the gateway again after commissioning.

When replacing the probe, stop the gateway and run `uv run python -m neuromast.bookcase.owner probe-replaced` before collecting new references. The command voids the current calibration even if the node is disconnected. The dry watch stays disabled until the owner collects fresh dry and moist references and commits a new fit with a threshold. The existing observe-only tokens continue to serve raw readings and disconnect notices.

## Poll and read the morning summary

- Poll with `uv run python -m neuromast.bookcase.poller --inbox "$HOME/.neuromast/bookcase-reader.db" poll --token-file "$NEUROMAST_BOOKCASE_HOME/read.token"`.
- Read the summary with `uv run python -m neuromast.bookcase.poller --inbox "$HOME/.neuromast/bookcase-reader.db" morning --token-file "$NEUROMAST_BOOKCASE_HOME/read.token"`.
- Replay the inbox with `uv run python -m neuromast.bookcase.poller --inbox "$HOME/.neuromast/bookcase-reader.db" inbox`.

The owner can run `poll` from a local timer. Each reader needs its own inbox path. The inbox commits new occurrence IDs and its cursor together. The poller exposes a cursor gap and replays the still-retained notes when it can. The terminal output records retrieval. A model run requires separate host evidence.

The gateway writes one shared summary at the scripted **08:30 Europe/London** time. If it starts later, it writes that day's summary when it resumes and records the actual time. Schedule `morning` at or shortly after the target to retrieve the scheduled occurrence and preceding gaps. The occurrence keeps the sensor and lamp states at the time of the summary and the retained score for the previous local date. A later read returns those same values, observation times and any declared units. The `gaps` list includes detected missing sample sequences alongside probe and link notices. A `sequence_gap` row identifies the node and boot, the last received sequence (`after`), the next received sequence (`seq`) and when the gateway detected the gap. `null` for lamp state or yesterday's scored crossing means no eligible record was available. The canopy and lamp integrations can supply `scored_crossing` and `lamp_state` under a subject visible to the bookcase grant.

The scripted grant allows one ordinary wake and one reserved wake per rolling day across the two local routes. The morning summary spends neither allowance.

The dry watch requires a scripted **30 minutes** of continuous fresh, above-threshold readings and rearms after a fresh reading at or below that threshold. A restart, a serial gap or a changed calibration resets the hold.

## Reference probe notice

An authenticated `soil_raw` report or read reply with `why: open_circuit` records this fixed message against the `rule:reference-probe-disconnected` occurrence. The gateway projects buffered authenticated reports before marking a closed or moved link unavailable, and keeps the occurrence if the next sample shows recovery.

> Reference probe disconnected. Check the connector before using its reading. The trial is being watered by hand.

Expect `unknown` with a null value and the last valid sample kept separately. With reserve available, the note's kind is `blind`. Once spent it is `summary`, and the same fault remains visible in the local poller. Keep its `occ:…` ID for the later Enviro+ `CHECK_PROBE` notice. Use the same ID when acknowledging or replaying that occurrence. The current terminal path has no LCD actuation. A missing USB session reports `no_response` with a recorded observation gap, including when rediscovery finds the same node at another terminal in the same tick. Check the fresh observation time and the paired thing ID after reconnecting.

If a reading goes unknown after commissioning, follow [Recover from a lost link](../../guides/recover-from-a-lost-link.md).

[All pages](../../llms.txt)
