set -eu
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
uv run python -m firmware.pico.deploy enviro-plus "$scratch/pico" --port /dev/rehearsal-pico > "$scratch/pico-install.txt"
uv run python -m firmware.esp32.deploy room-sensor "$scratch/esp32" --port /dev/rehearsal-esp32 > "$scratch/esp32-install.txt"
test -s "$scratch/pico/pico-build.json"
test -s "$scratch/pico/manifest.json"
test -s "$scratch/esp32/esp32-build.json"
test -s "$scratch/esp32/manifest.json"
printf '%s\n' 'scripted Pico: bundle and manifest built' 'scripted ESP32: bundle and manifest built'
uv run neuromast conformance run --json "$scratch/replay.json" > "$scratch/replay.txt"
test -s "$scratch/replay.json"
printf '%s\n' 'simulated plant: vector replay passed (no profile read)'
