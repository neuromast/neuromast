# Running the stdio drivers

From the project environment in `src/`, run `python -m <module> --config <file>`. Each process reads newline-delimited nm05 requests from stdin and flushes replies and notifications to stdout. Send `hello` with the installed thing ID first. Requests are read on a thread of their own and a `stop` is served ahead of any queued request; a P1S exchange in progress gives way to it, apart from a TCP or TLS connect already under way (at most its 3 s timeout). These source entry points use the repository’s v0.5 schemas.

| Driver | Module |
| --- | --- |
| nm-sim-p1s | `neuromast.adapters.nm_sim_p1s` |
| nm-sim-spectro | `neuromast.adapters.nm_sim_spectro` |
| nm-sim-tray | `neuromast.adapters.nm_sim_tray` |
| Bambu P1S | `neuromast.adapters.p1s` |
| Jetson camera | `neuromast.workers.camera` |

The simulator modules also support the fixture packages’ short module names when the launcher uses this directory as its working directory. The driver-config envelope and each simulator’s keys come from the design fixtures. For the spectrometer, supply a string `port` and list the qualified operations under `ops.acquire`. The instrument journal and simulated controller state live in `journal-<thing-id-suffix>.sqlite3`. Delegated adapters store the journal in their private `state` subdirectory. Direct scripted launches store it beside their config. Keep the journal directory for restarts and use a fresh directory for an independent simulation. [Authority setup](../../docs/guides/set-up-the-authority.md)

## P1S

The default driver is read-only. The config keys are `address` (printer LAN IP), `serial`, `ca_file` (trusted CA file or an empty string for system trust), and `access_code` (an object containing `secret_fd`). The launcher passes the open descriptor to the child. Live use requires paho-mqtt 2.x and a certificate valid for the LAN address. Each status request subscribes to that serial’s report topic and requests a fresh `pushall`.

For commissioned controls, the authority launches the driver with `installed.json`, the exact `manifest.json` bytes and `qual-*.json` records beside its config. The launcher supplies the verified installed firmware identity and a `vendor-serial:` locator. It owns account isolation and physical qualification. The runtime checks the record digest, firmware, model, documented interface, operation, class, direction, admission type and measured application delay.

The chamber light uses a bounded `pulse` with `for_ms`, implemented as one native flash. Enabling it requires qualifications for both `chamber_light.pulse` and `chamber_light.off`, listed under `ops.chamber_light` and the action’s `nm:site.qual`. The `off` qualification uses direction `towards` and the pulse’s declared safe state must be `off`. Stopping the printer domain uses `print.cancel`, stopping the light domain uses `chamber_light.off`, and stopping `all` attempts both installed operations. A qualified pause additionally needs an independent final gate supplied to `PrinterAdapter`. The stock MQTT entry has no such gate.

## Camera

The read-only driver takes three string config keys. Set `camera` to the Linux video device or an empty string to select recordings. Set `frames` to a directory of sorted 8-bit binary PGM frames and `calibration` to the calibration JSON file. Relative paths resolve beside the config. When OpenCV is absent, the worker reads the recordings once. A failed live read or an exhausted recording produces unknown readings.

An example calibration for recorded frames is shown below. The owner supplies the empty reference image and confirms the camera’s indicator at installation.

```json
{
  "purpose": "Check the two tray pockets",
  "indicator": true,
  "empty": "empty.pgm",
  "crop": [80, 60, 480, 360],
  "mask": [[10, 10, 460, 340]],
  "regions": {"left": [20, 20, 200, 300], "right": [250, 20, 200, 300]},
  "min_cov": 0.8,
  "delta": 30,
  "ttl_s": 60
}
```

Rectangles are `[x, y, width, height]`. The crop uses full-frame coordinates. Mask and pocket rectangles use crop-relative coordinates. Only pixels inside the mask are retained. The top and bottom rows of each pocket must show its fixed rim in the empty reference. A changed or dark rim excludes that column from analysis. The remaining visible fraction determines coverage. The comparison uses the pocket interior to classify occupancy. Objects that obscure only the interior can resemble contents. This heuristic needs calibration on the intended tray.

Captures contain cropped and masked PGM bytes. The returned digest covers precisely the bytes available through the handle. The frame tick and expiry use the worker’s clock.
