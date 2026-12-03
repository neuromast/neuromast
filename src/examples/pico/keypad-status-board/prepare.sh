#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy keypad-status-board "$scratch/bundle" --port "$PICO_PORT"
