"""Owner-installed bounds for benign PicoBricks loads."""

ACTUATION = "actuation"
MINUTE_MS = 60_000
LAMP_MAX_ON_MS = 500
LAMP_DUTY_PCT = 5
LAMP_ON_MS_PER_MIN = MINUTE_MS * LAMP_DUTY_PCT // 100
LAMP_WINDOW_MS = 750
RELAY_MAX_HOLD_MS = 800
RELAY_DUTY_PCT = 2
RELAY_ON_MS_PER_MIN = MINUTE_MS * RELAY_DUTY_PCT // 100
RELAY_WINDOW_MS = 250
WATCHDOG_MS = 100
OLED_MAX_ON_MS = 2_000
OLED_MIN_ON_MS = 250
OLED_MIN_GAP_MS = 5_000
OLED_MAX_ON_MS_PER_MIN = 6_000
OLED_WINDOW_MS = 2_500
OLED_POWER_UP_MS = 30
OLED_MESSAGES = {"ready": "Bench ready", "probe_out": "Check probe"}

LAMP = {
    "max_on_ms": LAMP_MAX_ON_MS,
    "duty_pct": LAMP_DUTY_PCT,
    "on_ms_per_min": LAMP_ON_MS_PER_MIN,
    "max_window_ms": LAMP_WINDOW_MS,
    "settle_ms": WATCHDOG_MS,
}
RELAY = {
    "max_on_ms": RELAY_MAX_HOLD_MS,
    "max_hold_ms": RELAY_MAX_HOLD_MS,
    "duty_pct": RELAY_DUTY_PCT,
    "on_ms_per_min": RELAY_ON_MS_PER_MIN,
    "max_window_ms": RELAY_WINDOW_MS,
    "settle_ms": WATCHDOG_MS,
}
OLED = {
    "max_on_ms": OLED_MAX_ON_MS,
    "on_ms_per_min": OLED_MAX_ON_MS_PER_MIN,
    "max_window_ms": OLED_WINDOW_MS,
    "settle_ms": WATCHDOG_MS,
    "min_gap_ms": OLED_MIN_GAP_MS,
}

# Scripted bounds and fixed patterns for the gated keypad.
KEYPAD_MIN_ON_MS = 100
KEYPAD_MAX_ON_MS = 500
KEYPAD_MAX_ON_MS_PER_MIN = 1_000
KEYPAD_MIN_GAP_MS = 100
KEYPAD_POWER_UP_MS = 10
KEYPAD_BRIGHTNESS = 2
KEYPAD_CHANNEL = 24
KEYPAD_MESSAGES = {"ready": (0, 1), "check": (4, 5)}
KEYPAD = {
    "max_on_ms": KEYPAD_MAX_ON_MS,
    "on_ms_per_min": KEYPAD_MAX_ON_MS_PER_MIN,
    "max_window_ms": LAMP_WINDOW_MS,
    "settle_ms": WATCHDOG_MS,
    "min_gap_ms": KEYPAD_MIN_GAP_MS,
}
