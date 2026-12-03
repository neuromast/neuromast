NEUROMAST_E2E_PICO="$BENCH_PORT" PICO_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    uv run pytest -q --board pico e2e/test_pico_samples.py::test_enviro_monitor
