uvx mpremote connect "$BENCH_PORT" exec 'import sys, os, esp32; print(sys.implementation); print(os.uname()); print(esp32.mcu_temperature())'
uvx mpremote connect "$BENCH_PORT" fs ls
