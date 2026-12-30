# Use a Raspberry Pi Zero 2 W

Run a sensor station on the Pi and share selected readings with a Jetson for local inference.

The Zero 2 W runs Linux. Install Neuromast on it as a host. A Pico or Pico 2 W runs MicroPython and connects to a host as a sensor board. You can start with just the Zero 2 W, add a USB sensor, then join two installations.

| Location | Work | Example |
|---|---|---|
| Zero 2 W alone | Sample its CPU temperature, memory and uptime | [Site](../../examples/fleet/pi-zero-site.json) · [Program](../../examples/fleet/pi-zero-program.json) |
| Zero 2 W with a digital sensor | Sample a named GPIO input | [Site](../../examples/fleet/pi-contact-site.json) · [Program](../../examples/fleet/pi-contact-program.json) |
| Zero 2 W with Pico | Read a soil channel, calculate a dry index and keep a local threshold running | [Site](../../examples/fleet/pi-pico-site.json) · [Program](../../examples/fleet/pi-pico-program.json) |
| Jetson with ESP32 | Combine the Pi's index with local room readings and run an approved model | [Site](../../examples/fleet/pi-jetson-site.json) · [Program](../../examples/fleet/pi-jetson-program.json) |

For an automatic plan with no hand-written inventory, run `.venv/bin/neuromast fleet commission --host pi_zero_2w` on the Pi after installation. It reports current memory and uptime. CPU temperature appears only if the kernel supplies a CPU sensor. The [site setup guide](commission-a-site.md) shows how to save the plan and select sensors.

## Rehearse the two sites

From `src/` on a development computer with Python 3.11 or later and uv, run `uv sync --locked` and `uv run python examples/fleet/rehearse_pi.py`. This runs the actual station and receiver graphs on scripted inputs, then removes the Pi reading. The local classifier works offline. The language model waits for a live deployment.

<!-- include: examples/fleet/rehearsal.txt -->
```text
Pi and Pico    Soil count 27800   Dry index 98.0
Link up       ESP32 26.0 C   Classifier inspect_pot
Link lost     ESP32 26.0 C   Classifier unknown
Scripted inputs only. USB, SSH and the language model stayed offline.
```

## Check the Pi on its own

Use Raspberry Pi OS Lite 64-bit, Python 3.11 or later and uv. The Zero 2 W has 512 MiB of RAM. Start with the runtime dependencies alone and keep large models on a separate host. When installing from the source archive, open `neuromast/src` on the Pi. Use a new private site directory for each installation.

<!-- include: docs/_snippets/zero_check.sh -->
```sh
uv sync --locked --no-dev
.venv/bin/neuromast fleet discover
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" init --site examples/fleet/pi-zero-site.json
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" plan examples/fleet/pi-zero-program.json
```

Look for `pi_zero_2w` set to true in discovery. If the device tree is missing or identifies another board, the Pi profile refuses to run. Copy the full `sha256:` revision from the plan in place of `REVISION` below.

<!-- include: docs/_snippets/zero_replay.sh -->
```sh
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" preflight REVISION
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" replay REVISION examples/fleet/pi-zero-readings.json
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" review REVISION
```

Replay uses [scripted inputs](../../examples/fleet/pi-zero-readings.json). The example flags available memory below 64 MiB. This is a teaching threshold. The CPU temperature comes from a CPU-labelled Linux thermal zone and measures the chip. Use an external sensor for air temperature.

If Linux exposes no CPU temperature, make a copy of both the program and the readings. Remove `cpu` from `steps` in the program and from the top level of the readings. The replay file should now contain only `memory` and `uptime`. Plan the edited program, then use the new revision and the edited readings for replay. Review the new revision before approving it.

After reviewing the plan, the owner can approve it locally. Repeat the review to get the state ID after approval.

<!-- include: docs/_snippets/zero_approve.sh -->
```sh
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" approve REVISION
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" review REVISION
```

Confirm the revision and changes. Replace `STATE_ID` with the `state_id` from this review and keep it for [receipt recovery](operate-a-site.md#recover-a-lost-reply).

<!-- include: docs/_snippets/zero_run.sh -->
```sh
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" deploy REVISION --if-state STATE_ID
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" status
```

Check that the expected revision is active and the readings are fresh. For continuous sampling run `.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" watch` in the foreground. From another terminal use the same home and `stop` to disable new cycles. Interrupting the watcher alone leaves the active revision enabled.

For unattended operation run `.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" config systemd` on the Pi. Use `$HOME/.neuromast/pi-station` for the Pico example. The command prints a [user service](../../examples/fleet/neuromast-fleet.service) with the installed paths. Review the unit, then save it as `~/.config/systemd/user/neuromast-fleet.service` under the site's account. If you run both stations, use separate service names and separate homes.

Stop the foreground watcher before starting the service. Run `systemctl --user daemon-reload` and then `systemctl --user enable --now neuromast-fleet.service`. Check `watching` in the site's status. A user service ordinarily starts at login. For operation before login, the owner must configure the account's user manager to start at boot. To remove the watcher from startup and exit it now, use `systemctl --user disable --now neuromast-fleet.service`. Use `fleet stop` on that home to disable the program too.

Check both `running` and `watching` after login or reboot. Inspect `journalctl --user -u neuromast-fleet.service` for startup or clock warnings. To retire the service, run `systemctl --user disable --now neuromast-fleet.service` and use the fleet `stop` command on the same home. Consider SD card endurance when choosing the interval. Each cycle records its outcome.

The Zero 2 W has no built-in battery-backed clock. After a power loss, check the date and time with `timedatectl status`. If the clock is behind recorded activity, fleet status shows `clock_ready` as false and `next` as `synchronize_host_clock`. Restore network time sync or set the correct time offline. The watcher warns once and resumes on schedule after the clock catches up, unless an interrupted cycle [needs inspection](operate-a-site.md#recover-a-lost-reply). Cached readings from a previous Linux boot remain unknown until sampled again. A new timestamp on the host clock cannot turn an expired reading back into a current one.

## Add a sensor to the Pi

Power the Zero 2 W through its power connector. Use a data-capable USB OTG adapter on the port marked USB for a Pico or ESP32. Check the power budget and avoid backfeeding the Pi. A separate powered hub may be appropriate for several boards. An analog probe needs an ADC. The example uses the Pico's ADC. Verify that the probe output stays within the ADC's input range. Never connect a 5 V signal to the Pi header.

The example dry index can fall outside 0 to 100. Record readings in wet soil, dry soil and with the probe disconnected before setting the scale or trusting the threshold. A floating wire can produce a plausible value. If the disconnected reading overlaps the normal range, use an independent way to detect a broken connection.

1. Run `uv sync --locked --no-dev --extra boards` on the Pi. Use `.venv/bin/neuromast` for later commands so the installed board tools remain available.
2. Follow the [dedicated board checks](edge-fleet.md#program-dedicated-usb-boards) and put the verified port, UID and channel in your own copy of the Pi and Pico inventory. The sample pin and the scale in the program need verification on your sensor. The sample program loads into RAM.
3. Follow the [deployment steps](edge-fleet.md#plan-and-approve) using `--home "$HOME/.neuromast/pi-station"` for every command. Use the Pi and Pico program and [station readings](../../examples/fleet/pi-pico-readings.json). The scripted count of 27800 produces a dry index of 98. Start the watcher and keep the full station revision for the next step.
4. For a Linux 1-Wire probe instead, use the [DS18B20 example](edge-fleet.md#add-another-sensor-through-an-adapter) on a Pi with the kernel driver already configured.

## Read a digital input directly

Check for a fitted 40-pin header. Some Zero 2 W boards ship with bare pads. You can run the host and USB examples without a header.

Use `uv sync --locked --no-dev --extra gpio` for the Linux GPIO driver. Include `--extra boards` as well if this installation uses USB samplers. Run `.venv/bin/neuromast fleet gpio-info --chip /dev/gpiochip0` on the Pi to read metadata without claiming any line.

Some OS images ship older Python bindings under the same `gpiod` name. The GPIO preflight checks for the v2 input API without opening a chip. If that check fails, install the GPIO extra in the same environment that runs the station. A passing check still leaves the line name, offset, direction and wiring to verify.

The contact example assumes an externally biased, active-low, 3.3 V input on BCM17. Treat the chip path, chip label, offset and line name as placeholders until verified against the running kernel and header. A GPIO offset and a physical header position use different numbering. Confirm the board is unpowered before changing wiring. Use only a dedicated sensor input and check for conflicting overlays, reserved functions and other consumers.

Use the contact site and program in a fresh home. [Replay a closed contact](../../examples/fleet/pi-contact-readings.json) with `true` and change it to `false` to try the opposite state. The driver checks the host, chip label, line name, direction and current use. It requests only the selected inputs, leaves the bias unchanged and releases the lines after the reading. A busy or mismatched line blocks that batch. The program samples a level every 15 seconds and can miss short pulses.

## Let the Jetson read one Pi value

The Jetson pulls a selected snapshot over SSH. The Pi continues sampling if the network goes away. This uses an existing, owner-configured SSH service. It requires no public Neuromast or Ollama endpoint. Synchronize both clocks before using expiry times.

**On the Pi**, test the snapshot locally. Run `.venv/bin/neuromast fleet --home "$HOME/.neuromast/pi-station" snapshot REVISION dry_index` with the active station revision. Check that only `dry_index` appears under `facts`. The command reads the last result without sampling the board. Share short labels and numbers. Peer text values can have up to 512 characters. A longer model response stays local and appears as unknown in the snapshot. Other readings remain available.

Check the **source** step name in your Pi program. The file example uses `dry_index`. Commissioning an ADC channel named `soil` with `--calibrate` creates the step `soil_dry_index` instead. Match that name in the Pi command and the receiving channel mapping.

Use a dedicated read key restricted to that exact snapshot. The line below is a template for the Pi account's authorized public keys. Replace the paths, station revision and public key. Keep the private key on the Jetson. Do not reuse a general login key or remove existing owner access.

<!-- include: docs/_snippets/zero_snapshot.txt -->
```text
restrict,command="/home/REPLACE_PI_ACCOUNT/neuromast/src/.venv/bin/neuromast fleet --home /home/REPLACE_PI_ACCOUNT/.neuromast/pi-station snapshot REVISION dry_index" ssh-ed25519 REPLACE_PUBLIC_KEY
```

**On the Jetson**, copy [zero-ssh.conf](../../examples/fleet/zero-ssh.conf) to an owner-only file such as `~/.ssh/neuromast-zero.conf` with mode 600. Replace its placeholders. Verify the Pi's SSH host key independently and register it in the owner's known hosts file. Keep the configuration, keys and fleet directory outside the agent's filesystem access.

<!-- include: examples/fleet/zero-ssh.conf -->
```text
Host nm-pi-sensor
    HostName REPLACE_PI_HOSTNAME
    User REPLACE_PI_ACCOUNT
    IdentityFile /home/REPLACE_OWNER/.ssh/neuromast-zero-read
    IdentitiesOnly yes
    UserKnownHostsFile /home/REPLACE_OWNER/.ssh/known_hosts
    StrictHostKeyChecking yes
    BatchMode yes
```

Test `ssh -F "$HOME/.ssh/neuromast-zero.conf" -T nm-pi-sensor neuromast-snapshot`. A working connection returns only the JSON snapshot and exits. The restricted command on the Pi selects the program and steps independently of the client.

Use a private copy of the Jetson and ESP32 inventory. Set the absolute SSH configuration path and the exact station revision. Replace the ESP32 placeholders and check the [local model prerequisites](edge-fleet.md#deploy-a-local-model). Run the regular plan and review sequence on the Jetson with the split program and [scripted readings](../../examples/fleet/pi-jetson-readings.json). Preflight checks the local SSH client and file permissions. The first approved cycle checks the link, samples the ESP32 and requires a fresh result before activation.

## Connect an agent and handle a lost link

Give the agent a separately named [fleet MCP connection](edge-fleet.md#connect-an-agent) for each host it should operate. A remote MCP connection needs its own restricted stdio command. Keep the snapshot key dedicated to reading. The [two-host Codex configuration](../../examples/fleet/two-hosts.toml) assumes that the agent’s SSH aliases use separate keys restricted to the correct `neuromast fleet --home /absolute/site serve` command. Add `--operate` to the fixed server command only when that connection should be able to deploy locally approved revisions. Each host has its own plans, owner reviews, watcher and stop command. Review each new source revision on the receiving host. Use [the operations guide](operate-a-site.md) to verify each side independently.

Ask the agent **“Show me the Pi's local measurements and the Jetson's last recommendation. Which inputs were measured, computed or inferred? Report any missing or expired inputs before suggesting a change.”**

A peer read keeps the source timestamp, unit, fact kind and simulation flag. The earlier expiry wins. After a lost connection, a stale sample, a stopped source or a changed station revision, the Jetson reports the index and its dependants as unknown. Independent ESP32 measurements continue. If the station program changes, update both the restricted command and the Jetson's pinned revision, then review a new plan. Stopping one site leaves the other running.

[Hardware evidence](../status.md) · [Fleet guide](edge-fleet.md) · [All pages](../llms.txt)
