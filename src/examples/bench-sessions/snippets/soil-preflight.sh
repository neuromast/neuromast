printf '%s' 'Verified ADC GPIO number: '
IFS= read -r SOIL_ADC_GPIO
printf '%s' 'Use the internal pull-down instead of a board-side resistor (yes or no): '
IFS= read -r SOIL_PULL
SOIL_PULL_DOWN=
PULL=
case "$SOIL_ADC_GPIO" in
    26|27|28)
        # The pull is set after the ADC, as the firmware does with --soil-pull-down.
        if [ "$SOIL_PULL" = yes ]; then
            SOIL_PULL_DOWN=1
            PULL="; Pin($SOIL_ADC_GPIO, Pin.IN, Pin.PULL_DOWN)"
        fi
        uvx mpremote connect "$BENCH_PORT" exec \
            "from machine import ADC, Pin; import time; a = ADC($SOIL_ADC_GPIO)$PULL
for _ in range(10):
    print(a.read_u16())
    time.sleep_ms(100)"
        ;;
    *) printf '%s\n' 'Stop: select a supported, independently verified Pico ADC GPIO.' >&2 ;;
esac
