"""Scripted device limits for the two ESP32-C3 lights."""

ACTUATION = "actuation"
CONFIRM_MS = 5_000
LAMP_MAX_ON_MS = 500
LAMP_DUTY_PCT = 5
WATCHDOG_MS = 250
# 12 out of 255 in one color channel, rounded down from a scripted 5% cap.
PIXEL_GREEN = 12

LAMP = {
    "max_on_ms": LAMP_MAX_ON_MS,
    "duty_pct": LAMP_DUTY_PCT,
    "on_ms_per_min": 60_000 * LAMP_DUTY_PCT // 100,
    "max_window_ms": 750,
    "settle_ms": 100,
}
