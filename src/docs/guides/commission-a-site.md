# Set up a site without writing JSON

Prepare a sensor station from a Linux host, check it with scripted readings and let an agent propose changes.

Run the commands locally as the owner. From `src/` on the target host install Python 3.11 or later and uv, then use `uv sync --locked --no-dev`. Include `--extra boards` for USB and `--extra gpio` for GPIO on Linux. Repeat the same extras on later syncs. If the runtime is already installed, use its `neuromast` executable. The [Pi guide](pi-zero-2w.md) covers memory, networking and wiring for the Zero 2 W.

## Get your first reading

From the installation directory on the target Linux host, run `.venv/bin/neuromast fleet commission`. The owner can take this local preview before approving a program. The first result includes a live Linux memory and uptime sample under `observed.host`. Check `kind`. A Raspberry Pi Zero 2 W should show `pi_zero_2w`. A Jetson should show `jetson`. A missing CPU thermal zone leaves the chip temperature null. The program and replay both omit that step.

This preview writes no files. USB ports stay closed unless you add `--identify-dedicated`. No sensor pins, model calls, downloads or SSH connections are needed. The results under `replay` are scripted. A simulated temperature or percentage tells you nothing about a real sensor.

Set `NM_HOME="$HOME/.neuromast/station"` and use a new or empty private directory. Keep it outside an agent’s shell and filesystem access. Run `.venv/bin/neuromast fleet --home "$NM_HOME" commission --save` to start with the host alone. Add `--host pi_zero_2w` or `--host jetson` to require that exact profile.

For a mixed site, select the inputs below in the same command before saving. Use a separate new directory for each installation. Saving stages the proposed program and its replay. It grants no approval and starts no watcher.

## Select the inputs

**Even a preview interrupts each board named by `--identify-dedicated`.** Confirm the port and use only an idle, dedicated MicroPython board with loads disconnected. Never use a paired controller or an output board. If you already know its identity, use `--board pot pico "$PICO_PORT" "$PICO_UID"` in place of the identification option. This keeps the serial port closed during commissioning.

Pick short lowercase names. Use GPIO numbers from the correct carrier diagram. Check the board variant, 3.3 V compatibility, pin functions and power budget before attaching anything. The provided numbers are examples.

| Equipment | Options to add to `commission` | What to check |
|---|---|---|
| Pico with an analog input | `--identify-dedicated pot pico "$PICO_PORT" --adc pot soil 28` | `soil` is a median of five ADC counts. Verify the signal actually reaches GP28. |
| PicoBricks inputs | `--identify-dedicated kit pico "$PICO_PORT" --digital kit button 10 --adc kit knob 26 --shtc3 kit air 4 5` | Use only after confirming the carrier pinout and the SHTC3. The sampler addresses 0x70. |
| ESP32-C3 with a DHT22 | `--identify-dedicated room esp32-c3 "$ESP_PORT" --dht22 room air 4` | `air_temperature` and `air_humidity` share one measurement. |
| Pi header contact | `--gpio door /dev/gpiochip0 17 GPIO17 low` | Verify the chip, offset, line name and polarity with `fleet gpio-info --chip /dev/gpiochip0` and the wiring. The check reads metadata only. Use a dedicated, externally biased input. |
| Remote Pi reading | `--peer dry_index nm-pi-sensor "$SSH_CONFIG" "$PI_REVISION" soil_dry_index` | Follow the [Pi guide](pi-zero-2w.md) for a restricted snapshot. Set the absolute configuration path and exact source revision. Share `soil_dry_index` on the Pi. |
| Other sensor with an installed driver | `--sensor probe "$WORKER" "$SHA256" number Cel` | Use an absolute path to an owner-reviewed [read-only adapter](edge-fleet.md#add-another-sensor-through-an-adapter). Verify the file digest, dependencies and output unit. |

Use `.venv/bin/neuromast fleet discover` to find USB port names. Prefer a stable name under `/dev/serial/by-id/`. More than one option can use the same registered board. Repeat the board option for another board. The accepted families are `pico`, `esp32` for the original ESP32, `esp32-c3` and `esp32-s3`. Both commissioning and manually written inventories enforce [pin limits by variant](add-a-sensor-board.md#dedicated-usb-inputs). Confirm the wiring locally. The sampler checks the platform, firmware's ESP32 family identifier if applicable and UID before using pins or installing code. A USB device name alone cannot establish a board's identity.

For a custom sensor the last two arguments are the result type and unit. Use `number` with a unit such as `Cel`, or `none` for a unitless value. Use `boolean none` for a switch and `text none` for a label. The scripted preview uses 21.5, true or `ready` respectively. Replace these values in your copy of the rehearsal to check the useful range. A null sample represents loss. The executable runs only after approval and deployment.

## Calibrate and choose a decision

Start with the raw ADC counts. Record several samples in wet soil, dry soil and with the probe disconnected. In a new site add `--calibrate soil "$WET" "$DRY" "$OPEN_MAX"`. Use the wet count first, even if it is larger. The generated `soil_dry_index` maps wet to 0 and dry to 100. The program keeps both counts in a `dry_index` step. A value exactly at an `--above` limit does not raise the flag. Other values can fall outside that range. Use it as an index. It does not measure water content.

The optional open band marks counts at or below its upper bound as unknown. It must end below both endpoints. If the disconnected values overlap the useful range, enter `none` for the last argument and arrange independent fault detection. A floating input can look plausible.

To flag a high index locally, add `--above soil_dry_index 75`. On the remote receiver use `--above dry_index 75` for its local step name. Set the value to a threshold you have checked. The comparison is strict. It requests no physical action.

To summarize that flag on a model host, add `--model "$TAG" "$MODEL_SHA256"`. The model receives the Boolean flag alone. Without `--above`, it summarizes available memory below 64 MiB. Deployment checks that true produces `inspect` and false produces `wait`. A failed check prevents activation. Keep the larger model on the Jetson when using the 512 MiB Pi.

The default uses cached weights from a local Ollama service. See [model setup and licensing](edge-fleet.md#deploy-a-local-model). To register a separate managed runtime, add `--managed-ollama "$OLLAMA_BIN" "$BINARY_SHA256" "$MODEL_DIR" --ollama-port 12434`. Check both digests independently. Use absolute paths and a dedicated local port. Add `--require-gpu` if a CPU result should fail deployment. Add `--allow-pull` only if you want to allow a missing model to be downloaded during an approved deployment.

## Run a model without a standing service

The owner can register a local Ollama executable and a private model directory. An approved program can then start the runtime, verify and test the model, use the result and stop the service after each cycle. For fast repeated inference, keep an existing loopback daemon running and omit `--managed-ollama`.

1. On the Jetson, verify your JetPack and GPU driver versions. Obtain a compatible ARM64 Ollama build from a trusted source. Keep the executable and its companion libraries in their expected layout. This path needs Linux with procfs. It requires no system service or elevated installer.
2. Verify the executable with its publisher or a trusted release record. Read its SHA-256 with `sha256sum /absolute/path/to/ollama`. Use the binary's real path. Its owner must be the service account or root. It must have no set-ID bits and no group or public write permission. Protect the parent directories and libraries as well.
3. Choose an unused loopback port, for example `12434`. Create a separate model directory owned by the fleet account, with mode 700. For offline use, put the approved Ollama cache there, including its manifest and blobs. Leave enough room for the selected model. The binary digest and the model manifest digest identify different files.
4. From `src/`, substitute your own paths and verified binary digest in this example. Verify the example model pin against your own cache. Set `NM_HOME="$HOME/.neuromast/jetson-local"` for the review commands that follow this example. Omit `--save` to preview. Use `--host linux` for a generic Linux rehearsal. Add `--require-gpu` to refuse inference if the runtime cannot confirm a positive GPU allocation for this exact model. A positive allocation can include CPU work. If your application requires GPU-only execution, verify that separately on your hardware. Add `--allow-pull` only if you approve downloading the selected tag when absent. Changing a pin or policy requires review of a new plan.

<!-- include: docs/_snippets/managed_model.sh -->
```sh
.venv/bin/neuromast fleet --home "$HOME/.neuromast/jetson-local" commission --save --host jetson \
  --model qwen2.5:1.5b 65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b \
  --ollama-port 12434 --managed-ollama /absolute/path/to/ollama REPLACE_EXECUTABLE_SHA256 /absolute/path/to/models
```

Run preflight and replay, then review the exact plan locally. Preflight checks binary identity, directory access, free space, port availability and the model manifest without starting a process. It cannot confirm missing weight files, model quality or GPU performance. Hand-written inventories may set `startup_timeout_s` from 1 to 120 seconds and `min_free_mib` under `managed_ollama`. The defaults are 30 seconds and no minimum. The space check runs before startup and does not reserve disk space.

Only the locally approved revision may start a service. It uses the registered port on `127.0.0.1`, a temporary home, a minimal environment, disabled Ollama cloud features and the persistent model directory. It never adopts or stops another service. Use a trusted Linux host. Ollama's loopback API does not isolate other local users. The executable is trusted code, and cloud settings do not replace network access controls.

The cycle's `runtimes` list reports completed stages and counts of successful API responses. `ready` means the child owned the listener and returned a valid inventory. `stopped` means its process group was cleaned up. A separate guard notices when its parent disappears. A stop or revocation interrupts a blocked managed inference. The cache persists across cycles. A cold load adds time, so check sample expiry when choosing the sampling interval.

If `managed_port_busy` appears, inspect the local service or choose another port in a new reviewed plan. During a running program, independent sensor readings can remain available while the model result is unknown. Once the port is free, the next supervised cycle can start a fresh runtime. For `managed_binary_changed`, verify the updated installation and its libraries before changing a pin. For `gpu_allocation_unconfirmed`, check JetPack, device access and Ollama compatibility.

## Review and run

The output distinguishes host observations, owner-supplied choices, blocked dependencies and untested hardware. The proposed program runs every 60 seconds by default, with at least ten seconds between manual device accesses. Choose a sampling interval with `--interval` in seconds from 10 to 1800.

After `--save`, copy the complete `sha256:` revision into `REV` and keep using the same `NM_HOME`. Run these from the installation directory.

1. Use `.venv/bin/neuromast fleet --home "$NM_HOME" preflight "$REV"`. Resolve missing dependencies before proceeding.
2. Use `.venv/bin/neuromast fleet --home "$NM_HOME" replay "$REV" "$NM_HOME/readings.json"`. A site with a board, GPIO or SSH input also has `outage.json`. Replay that file to see what survives a missing device. The rehearsal chooses a remote link first. It skips the language model.
3. Use `.venv/bin/neuromast fleet --home "$NM_HOME" review "$REV"`. Check the actual inventory, any generated board code, model access, interval and read steps. An edited `program.json` must go through `plan` and a fresh review.
4. Only the owner can authorize this revision with `.venv/bin/neuromast fleet --home "$NM_HOME" approve "$REV"`. Repeat the review after approval. Confirm `approved` is true, check the diff again and save the current `state_id` as `STATE`. Approval alone leaves the deployment state unchanged.
5. An agent with the operating tools can now use the revision with that `if_state`. To deploy locally use `.venv/bin/neuromast fleet --home "$NM_HOME" deploy "$REV" --if-state "$STATE"`. If the reply is lost, use `.venv/bin/neuromast fleet --home "$NM_HOME" history --receipt "$STATE"`. A changed state requires a new review.
6. Check `.venv/bin/neuromast fleet --home "$NM_HOME" show` for the first live cycle. Use `watch` for repeated sampling and `stop` to disable future cycles on this host.

See [Operate a site](operate-a-site.md) for registration, rollback and lost replies. Keep `site.json` private. Agent-facing tools expose the selected channel names and capabilities. Wiring and device access remain local.

[All pages](../llms.txt)
