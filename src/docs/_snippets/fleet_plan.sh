FLEET_HOME="$(mktemp -d)"
.venv/bin/neuromast fleet --home "$FLEET_HOME" init --site examples/fleet/jetson-site.json
.venv/bin/neuromast fleet --home "$FLEET_HOME" plan examples/fleet/jetson-program.json
