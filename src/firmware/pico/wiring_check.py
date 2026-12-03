"""Read-only wiring check for one Pico ADC pin: is anything connected to it?

Run it from RAM with `mpremote run`, before any Neuromast bundle owns the console. It reads the
pin first with the internal pull-down, then with the pull-up. An open pin follows the pull, low
and then full scale; a pin with a source on it barely moves. It prints the two medians and one
verdict. It drives no output, writes nothing to flash and ends with no pull on the pin.

On 27 Nov the owner's soil socket read a median of 288 with the pull-down and 65,535 with the
pull-up while the probe sat in damp soil (real): the probe gave the pin no path. The thresholds
below are scripted, set from that pair and the datasheet pulls, and unverified on other probes.
"""

PIN = 28  # `python -m firmware.pico.wiring` writes the owner's verified ADC pin here.
ADC_PINS = (26, 27, 28)
SAMPLES = 31  # Odd, so the median is one sample.
DISCARD = 2  # Conversions dropped after each pull change.
SETTLE_MS = 10  # Scripted settling time after each pull change.
OPEN_SPAN = 40_000  # Scripted: the pulls move an open pin by at least this many counts.
CONNECTED_SPAN = 8_000  # Scripted: a driven pin moves by at most this many counts.

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import ADC, Machine, PinFactory


def verdict(down: int, up: int) -> str:
    """Name the wiring from the medians read with the pull-down and with the pull-up."""
    span = up - down if up > down else down - up
    about = (down + up) // 2
    if span >= OPEN_SPAN:
        return "open, no path to the pin"
    if span <= CONNECTED_SPAN:
        return "connected, about " + str(about)
    return "weak path, about " + str(about) + ": the pulls move it by " + str(span) + " counts"


def pulled(
    adc: "ADC", pins: "PinFactory", pin: int, pull: int, sleep_ms: "Callable[[int], None]"
) -> "list[int]":
    """Set one pull after the ADC exists, as the firmware does, and return sorted samples."""
    pins(pin, pins.IN, pull)
    sleep_ms(SETTLE_MS)
    for _ in range(DISCARD):
        adc.read_u16()
    samples = [adc.read_u16() for _ in range(SAMPLES)]
    samples.sort()
    return samples


def check(machine: "Machine", sleep_ms: "Callable[[int], None]", pin: int) -> "list[str]":
    """Read the pin both ways and return the report, one line per item."""
    if pin not in ADC_PINS:
        raise ValueError("choose one of the Pico ADC pins GP26, GP27 or GP28")
    pins = machine.Pin
    adc = machine.ADC(pin)
    try:
        down = pulled(adc, pins, pin, pins.PULL_DOWN, sleep_ms)
        up = pulled(adc, pins, pin, pins.PULL_UP, sleep_ms)
    finally:
        pins(pin, pins.IN)  # Leave no pull on the pin.
    lines = ["wiring check GP" + str(pin) + " (read-only; nothing written to flash)"]
    for name, samples in (("pull-down", down), ("pull-up", up)):
        lines.append(
            name
            + ": median "
            + str(samples[SAMPLES // 2])
            + ", range "
            + str(samples[0])
            + " to "
            + str(samples[-1])
            + ", "
            + str(SAMPLES)
            + " samples"
        )
    lines.append(verdict(down[SAMPLES // 2], up[SAMPLES // 2]))
    return lines


def main() -> None:
    sys = __import__("sys")
    if "RP2350" in getattr(sys.implementation, "_machine", ""):
        # RP2350-E9: the internal pull-down can hold a released pin high, so the test misleads.
        print("stop: RP2350-E9 makes the internal pull-down unreliable; meter the pin instead")
        return
    machine: Machine = __import__("machine")
    time = __import__("time")
    for line in check(machine, time.sleep_ms, PIN):
        print(line)


if __name__ == "__main__":
    main()
