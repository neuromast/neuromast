(
    set -eu
    uv run python -m firmware.pico.wiring "${SOIL_ADC_GPIO:?}" "$BENCH_HOME/wiring" \
        --port "${BENCH_PORT:?}" > "$BENCH_HOME/wiring.sh"
    cat "$BENCH_HOME/wiring.sh"
    mpremote() { uvx mpremote "$@"; }
    . "$BENCH_HOME/wiring.sh"
)
