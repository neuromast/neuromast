NEUROMAST_E2E_ESP32_PORT="$BENCH_PORT" NEUROMAST_E2E_ESP32_LINK_KEY_FILE="$BENCH_HOME/link.hex" \
    NEUROMAST_E2E_ESP32_PROFILE=c3-button-led \
    uv run python -m pytest -q --board esp32 \
    'e2e/test_esp32_samples.py::test_esp32_discovery_and_reads[c3-button-led-refs0]'
