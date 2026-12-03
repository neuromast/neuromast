uvx mpremote connect "$BENCH_PORT" exec "from machine import I2C, Pin; import time
i2c = I2C(0, sda=Pin(4), scl=Pin(5), freq=100000)
i2c.writeto(0x70, b'\x35\x17')
time.sleep_ms(1)
i2c.writeto(0x70, b'\xef\xc8')
data = i2c.readfrom(0x70, 3)
i2c.writeto(0x70, b'\xb0\x98')
print(hex(data[0] << 8 | data[1]), hex(data[2]))"
