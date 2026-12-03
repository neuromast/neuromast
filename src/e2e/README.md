# End-to-end checks

Run these read-only checks from `src/` with the locked uv environment.

`scripts/check` collects `tests/`. Run `e2e/` explicitly. Every board run
requires `--board` on that invocation. Environment variables supply paths.
Close other programs using the board's port before opening an authenticated session.

| Board | Sample | Command | Reads | Mode |
| --- | --- | --- | --- | --- |
| Mac simulator | Reference plant | `uv run pytest -q e2e/test_mac_sim.py` | Scripted soil on a temporary simulated device | Read-only |
| Pico | Enviro+ | `uv run pytest -q --board pico e2e/test_pico_samples.py -k enviro_monitor` | Temperature, humidity, pressure, gas resistance and illuminance | Read-only |
| Pico | Soil watch | `uv run pytest -q --board pico e2e/test_pico_samples.py -k soil_watch` | Soil probe count | Read-only |
| Pico | PicoBricks passive sensors | `uv run pytest -q --board pico e2e/test_pico_samples.py -k read_sensors` | Soil (or its open circuit), light, potentiometer, SHTC3 temperature and humidity, button | Read-only |
| Pico | Series-stop LED | `uv run pytest -q --board pico e2e/test_pico_samples.py -k led_pulse_with_stop` | Button and boot latch | Read-only |
| Pico | OLED notice | `uv run pytest -q --board pico e2e/test_pico_samples.py -k oled_notice` | Button and boot latch | Read-only |
| Pico | RGB keypad status | `uv run pytest -q --board pico e2e/test_pico_samples.py -k keypad_status_board` | All pad values and boot latch | Read-only |
| Pico | PicoBricks light sensor | `uv run pytest -q -s --board pico e2e/test_pico_led_loop.py` | ADC change with a separately switched bench light | Read-only |
| ESP32 | Room sensor | `uv run pytest -q --board esp32 e2e/test_esp32_samples.py -k room-sensor` | Die temperature and reed contact state | Read-only |
| ESP32 | C3 button LED | `uv run pytest -q --board esp32 e2e/test_esp32_samples.py -k c3-button-led` | External button | Read-only |
| ESP32 | CyberBrick core | `uv run pytest -q --board esp32 e2e/test_esp32_samples.py -k cyberbrick-core` | Onboard button | Read-only |
| Jetson | Camera worker | `uv run pytest -q --board jetson e2e/test_jetson_worker.py` | Clear lens sample and classified tray regions | Read-only |

Use a Pico already paired on the chosen profile. Set `NEUROMAST_E2E_PICO` to
the confirmed serial path and `PICO_LINK_KEY_FILE` to the paired device's private
lowercase hex link-key file. Keep button pads released for the idle checks.
For the PicoBricks ambient light check, keep the board-controlled lamp disconnected.
Set `PICO_LIGHT_MIN_DELTA` to a positive ADC count difference established for the rig.
Use the terminal prompts to switch the separately powered bench light by hand.

On ESP32, set `NEUROMAST_E2E_ESP32_PROFILE` to the pre-installed sample's profile,
`NEUROMAST_E2E_ESP32_PORT` to the confirmed serial path and
`NEUROMAST_E2E_ESP32_LINK_KEY_FILE` to the paired device's private hex link-key file.

On the Jetson, set `NEUROMAST_E2E_JETSON` to the owner-reviewed live camera config.
The uv environment needs OpenCV, a clear calibrated tray and an indicator in view
of the operator. The test supplies an empty recording source, so a missing live
frame fails the check. [Camera worker guide](../docs/guides/set-up-the-jetson-camera-worker.md)

Use the owner's [bench cards](../examples/bench-sessions/README.md) for plans to witness
local stop, loss, device refusal and approval in a separate authorized actuation session.
Physical results are pending. [Safety](../docs/safety.md)
