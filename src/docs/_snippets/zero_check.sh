uv sync --locked --no-dev
.venv/bin/neuromast fleet discover
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" init --site examples/fleet/pi-zero-site.json
.venv/bin/neuromast fleet --home "$HOME/.neuromast/zero-health" plan examples/fleet/pi-zero-program.json
