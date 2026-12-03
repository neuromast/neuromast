#!/bin/sh
set -eu
: "${PICO_PORT:?Set PICO_PORT to the verified serial path}"
: "${SOIL_ADC_GPIO:?Set SOIL_ADC_GPIO to the verified ADC GPIO}"
: "${SOIL_OPEN_MAX:?Set SOIL_OPEN_MAX to the measured open-band ceiling}"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/neuromast-pico.XXXXXXXX")"
uv run python -m firmware.pico.deploy picobricks-read-reduced "$scratch/bundle" --port "$PICO_PORT" \
  --soil-pin "$SOIL_ADC_GPIO" --soil-open-max "$SOIL_OPEN_MAX"
