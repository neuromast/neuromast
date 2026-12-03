(
    set -eu
    uv run python -m firmware.esp32.deploy room-sensor "$BENCH_HOME/bundle" --port "${BENCH_PORT:?}" > "$BENCH_HOME/install.sh"
    uv run python -m firmware.esp32.deploy room-sensor "$BENCH_HOME/rebuilt" --port "$BENCH_PORT" > "$BENCH_HOME/rebuilt.sh"
    diff -r "$BENCH_HOME/bundle" "$BENCH_HOME/rebuilt"
    cat "$BENCH_HOME/bundle/esp32-build.json" "$BENCH_HOME/install.sh"
)
