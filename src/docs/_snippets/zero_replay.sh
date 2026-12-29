.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" preflight REVISION
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" replay REVISION examples/fleet/pi-zero-readings.json
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" review REVISION
