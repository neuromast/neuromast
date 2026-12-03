(
    set -eu
    uv run python -m firmware.pico.deploy picobricks-read-sensors "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/install.sh"
    uv run python -m firmware.pico.deploy picobricks-read-sensors "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" \
        --soil-pin "${SOIL_ADC_GPIO:?}" --soil-open-max "${SOIL_OPEN_MAX:?}" ${SOIL_PULL_DOWN:+--soil-pull-down} > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/pico-build.json" "$BENCH_HOME/install.sh"
)
