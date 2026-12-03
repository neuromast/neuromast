"""MicroPython bindings for a legacy PicoBricks and a Pimoroni Pico Enviro+."""

from firmware.pico.limits import (
    LAMP_MAX_ON_MS,
    OLED_MAX_ON_MS,
    OLED_MESSAGES,
    OLED_MIN_GAP_MS,
    OLED_MIN_ON_MS,
    OLED_POWER_UP_MS,
)

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico._types import (
        BME,
        BMEDriver,
        DHTDriver,
        Framebuf,
        LTRDriver,
        PimoroniI2C,
        StatusBus,
        StatusMachine,
    )
    from firmware.pico._types import DHT11 as DHT11
    from firmware.pico._types import Board as Board
    from firmware.pico._types import Machine as Machine
    from firmware.pico._types import Pin as Pin
    from firmware.pico._types import Reading as Reading


# PicoBricks GP27 is the onboard LDR. The soil probe uses the spare ADC.
SOIL_PIN = 28
LIGHT_PIN = 27
DHT_PIN = 11
BRICKS_BUTTON_PIN = 10
LAMP_PIN = 15
RELAY_PIN = 12
STOP_SENSE_PIN = 16
ENVIRO_BUTTON_PIN = 12
DHT_PERIOD_MS = 2_000
BME_PERIOD_MS = 2_000
BME_REFS = ("temperature", "pressure", "humidity", "gas_resistance")
SOIL_ADC_PINS = (26, 27, 28)
OLED_SDA_PIN = 4
OLED_SCL_PIN = 5
OLED_ENABLE_PIN = 15
OLED_ADDRESS = 0x3C
OLED_WIDTH = 128
OLED_PAGES = 8
# SSD1306 commands, not bus addresses: set the column range, then the page range.
OLED_COLUMNS = 0x21
OLED_PAGE_RANGE = 0x22
# SSD1306 power-up with the internal charge pump, in the order Robotistan's picobricks.py sends
# it, as one command stream (control byte 0x00). Contrast 0x7F, not 0xFF, slows burn-in.
OLED_INIT = (
    b"\x00\xae\x20\x00\x40\xa1\xa8\x3f\xc8\xd3\x00\xda\x12"
    b"\xd5\x80\xd9\xf1\xdb\x30\x81\x7f\xa4\xa6\x8d\x14\xaf"
)
BENCH_CONFIRM_MS = 5_000  # Scripted local approval window, separate from the signed admission.


class Output:
    """Cut a Pico GPIO at the admitted deadline even while the USB loop stalls."""

    def __init__(self, machine: "Machine", pin: "Pin") -> None:
        self._machine = machine
        self._write = pin.value
        self._timer = machine.Timer(-1)
        self._mode = machine.Timer.ONE_SHOT
        self._cutoff = self.cut
        self._end_ms = 0
        self._on = False
        self._requested = False

    def cut(self, _source: object = None) -> None:
        """De-energize from a hard interrupt using the pre-bound pin writer."""
        self._write(0)
        self._on = False

    def request(self, on: bool) -> None:
        """Defer activation until the node has supplied a deadline."""
        self._requested = on
        if not on:
            self.cut()
            if self._end_ms:
                self._timer.deinit()
                self._end_ms = 0

    def apply(
        self, end_ms: int, clock: "Callable[[], int]", permitted: "Callable[[], bool]"
    ) -> bool:
        """Arm an absolute cutoff without reviving an output whose timer fired."""
        if not self._requested or end_ms == self._end_ms:
            return False
        state = self._machine.disable_irq()
        try:
            now_ms = clock()
            if not permitted():
                return False
            if end_ms <= now_ms or (self._end_ms and (not self._on or now_ms >= self._end_ms)):
                return False
            self._timer.init(
                mode=self._mode, period=end_ms - now_ms, callback=self._cutoff, hard=True
            )
            self._end_ms = end_ms
            self._on = True
            self._write(1)
            return True
        finally:
            self._machine.enable_irq(state)


class StoppedOutputs:
    """Share the local stop input and deadline path across acting Pico boards."""

    def __init__(
        self, machine: "Machine", clock: "Callable[[], int]", pins: "dict[str, int]"
    ) -> None:
        pin = machine.Pin
        self._outputs = {
            ref: Output(machine, pin(number, pin.OUT, value=0)) for ref, number in pins.items()
        }
        self._cut_outputs = tuple(output.cut for output in self._outputs.values())
        self._machine = machine
        self._clock = clock
        self.stop_tripped = False
        self._stop = pin(STOP_SENSE_PIN, pin.IN, pin.PULL_DOWN)
        self._stop.irq(handler=self._stop_opened, trigger=pin.IRQ_FALLING, hard=True)
        self._permitted = self._can_act

    def stop_closed(self) -> bool:
        return bool(self._stop())

    def _can_act(self) -> bool:
        return self.stop_closed() and not self.stop_tripped

    def _stop_opened(self, _pin: object) -> None:
        self.stop_tripped = True
        index = 0
        while index < len(self._cut_outputs):
            self._cut_outputs[index]()
            index += 1

    def reset_stop(self) -> bool:
        """Clear the sensed interlock only while the physical contact is closed."""
        state = self._machine.disable_irq()
        try:
            if not self.stop_closed():
                return False
            self.stop_tripped = False
            return True
        finally:
            self._machine.enable_irq(state)

    def apply(self, ref: str, end_ms: int) -> bool:
        """Set the local timer from the deadline C1 recorded before returning its reply."""
        return self._outputs[ref].apply(end_ms, self._clock, self._permitted)


class LocallyConfirmed(StoppedOutputs):
    """Spend a fresh local button press on one signed, self-ending effect."""

    def __init__(self, machine: "Machine", clock: "Callable[[], int]", ref: str, pin: int) -> None:
        super().__init__(machine, clock, {ref: pin})
        digital = machine.Pin
        self._button = digital(BRICKS_BUTTON_PIN, digital.IN, digital.PULL_DOWN)
        self._confirm_until = 0
        self._committed = False

    def button_pressed(self) -> bool:
        return bool(self._button())

    def confirm_pulse(self) -> None:
        if not self._committed and self._can_act():
            self._confirm_until = self._clock() + BENCH_CONFIRM_MS

    def read(self, name: str) -> "Reading":
        if name == "button":
            return self.button_pressed(), None
        if name == "series_stop":
            return ("closed" if self._can_act() else "open"), None
        if name == "owner_enable":
            enabled = self._committed or self._clock() < self._confirm_until
            return ("closed" if enabled else "open"), None
        raise KeyError(name)

    def _request(self, ref: str, valid: bool) -> bool:
        # Keep owner_enable closed only for the current command until C1 settles it.
        self._committed = valid and self._clock() < self._confirm_until and self._can_act()
        self._confirm_until = 0
        self._outputs[ref].request(self._committed)
        return self._committed


class NoticeOLED(LocallyConfirmed):
    """Show a fixed message through a normally-off power and bus isolation gate.

    The panel is written one 128-byte page at a time. A whole 1 KB frame in one transfer timed
    out on the owner's SSD1306 at 100 kHz (real, 27 Nov), so no write here carries a full frame.
    """

    def __init__(
        self,
        machine: "StatusMachine",
        clock: "Callable[[], int]",
        wait_ms: "Callable[[int], None]",
    ) -> None:
        super().__init__(machine, clock, "oled", OLED_ENABLE_PIN)
        pin = machine.Pin
        self._bus: StatusBus = machine.I2C(
            0, sda=pin(OLED_SDA_PIN, pin.IN), scl=pin(OLED_SCL_PIN, pin.IN), freq=400_000
        )
        framebuf: Framebuf = __import__("framebuf")
        self._page = bytearray(OLED_WIDTH)
        self._canvas = framebuf.FrameBuffer(self._page, OLED_WIDTH, 8, framebuf.MONO_VLSB)
        self._window = bytearray((0x00, OLED_COLUMNS, 0, OLED_WIDTH - 1, OLED_PAGE_RANGE, 0, 0))
        self._data: list[bytes | memoryview] = [b"\x40", memoryview(self._page)]
        self._wait_ms = wait_ms
        self._message = ""
        self._next_ms = 0

    def read(self, name: str) -> "Reading":
        if name == "notice_ready":
            ready = self._committed or self._clock() >= self._next_ms
            return ("closed" if ready else "open"), None
        return super().read(name)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        if ref != "oled":
            raise KeyError(ref)
        message = args.get("msg") if args else None
        value = args.get("for_ms") if args else None
        duration = value if type(value) is int else 0
        valid = OLED_MIN_ON_MS <= duration <= OLED_MAX_ON_MS
        text = OLED_MESSAGES.get(message, "") if isinstance(message, str) else ""
        if self._request(ref, valid and bool(text) and self._clock() >= self._next_ms):
            self._message = text
            self._next_ms = self._clock() + duration + OLED_MIN_GAP_MS
        else:
            self._message = ""

    def apply(self, ref: str, end_ms: int) -> bool:
        if not super().apply(ref, end_ms):
            return False
        try:
            self._wait_ms(OLED_POWER_UP_MS)
            if not self._can_act() or self._clock() >= end_ms:
                return False
            self._paint()
        except OSError:
            # A lost display bus cuts the gate and requires a local reset.
            self._stop_opened(None)
            return False
        return True

    def _paint(self) -> None:
        """Power the panel up, then write each page: its address window, then its 128 bytes."""
        bus = self._bus
        bus.writeto(OLED_ADDRESS, OLED_INIT)
        for page in range(OLED_PAGES):
            self._canvas.fill(0)
            if page == 0:
                self._canvas.text(self._message, 0, 0)
            self._window[5] = self._window[6] = page
            bus.writeto(OLED_ADDRESS, self._window)
            bus.writevto(OLED_ADDRESS, self._data)


class PicoBricksRead:
    """Read only the sensors selected by the verified legacy or reduced pin map."""

    def __init__(
        self,
        machine: "Machine",
        clock: "Callable[[], int]",
        *,
        legacy: bool,
        soil_pin: int = SOIL_PIN,
        soil_open_max: int = 0,
        soil_pull_down: bool = False,
    ) -> None:
        if soil_pin not in ((SOIL_PIN,) if legacy else SOIL_ADC_PINS):
            raise ValueError("soil pin conflicts with the profile or is outside the Pico ADC pins")
        if type(soil_open_max) is not int or not 0 <= soil_open_max < 65535:
            raise ValueError("soil open band must end within the ADC range below full scale")
        pin = machine.Pin
        self._button = pin(BRICKS_BUTTON_PIN, pin.IN, pin.PULL_DOWN)
        self._soil = machine.ADC(soil_pin)
        if soil_pull_down:
            # Set only after the ADC exists: MicroPython keeps this pull, and the ADC still
            # reads. An open probe then reads low instead of floating.
            pin(soil_pin, pin.IN, pin.PULL_DOWN)
        self._soil_open_max = soil_open_max
        self._light = machine.ADC(LIGHT_PIN) if legacy else None
        self._dht: DHT11 | None = None
        if legacy:
            dht: DHTDriver = __import__("dht")
            self._dht = dht.DHT11(pin(DHT_PIN, pin.IN))
        self._clock = clock
        self._dht_next_ms = 0
        self._temperature: Reading = None, "warming_up"
        self._humidity: Reading = None, "warming_up"
        # Each fact's last observation: raw value (kept when classified), reason and time.
        # Only the local status screen reads this; nothing on the wire exposes the raw count.
        self.seen: dict[str, tuple[int | float | bool | None, str | None, int]] = {}

    def button_pressed(self) -> bool:
        return bool(self._button())

    def stop_closed(self) -> bool:
        return True

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        raise KeyError(ref)

    def read(self, name: str) -> "Reading":
        """Read a sensor or return the reason its value is missing."""
        if name == "button":
            pressed = self.button_pressed()
            self.seen[name] = (pressed, None, self._clock())
            return pressed, None
        if name in ("soil_raw", "light_raw"):
            adc = self._soil if name == "soil_raw" else self._light
            if adc is None:
                raise KeyError(name)
            reading: Reading
            try:
                if name == "soil_raw":
                    # The median of three back-to-back conversions, so that one stray sample
                    # cannot pass an open probe off as a fresh count.
                    first, second, third = adc.read_u16(), adc.read_u16(), adc.read_u16()
                    value = max(min(first, second), min(max(first, second), third))
                else:
                    value = adc.read_u16()
            except OSError:
                value, reading = None, (None, "no_response")
            else:
                if not 0 <= value <= 65535:
                    reading = None, "out_of_range"
                elif name == "soil_raw" and value <= self._soil_open_max:
                    reading = None, "open_circuit"
                else:
                    reading = value, None
            self.seen[name] = (value, reading[1], self._clock())
            return reading
        if name not in ("temperature", "humidity") or self._dht is None:
            raise KeyError(name)
        now = self._clock()
        if now >= self._dht_next_ms:
            self._dht_next_ms = now + DHT_PERIOD_MS
            try:
                self._dht.measure()
                temperature, humidity = self._dht.temperature(), self._dht.humidity()
            except OSError:
                temperature = humidity = None
                self._temperature = self._humidity = (None, "no_response")
            except Exception:
                # MicroPython's drivers/dht/dht.py raises a bare Exception("checksum error").
                temperature = humidity = None
                self._temperature = self._humidity = (None, "fault")
            else:
                self._temperature = (
                    (temperature, None) if 0 <= temperature <= 50 else (None, "out_of_range")
                )
                self._humidity = (
                    (humidity, None) if 0 <= humidity <= 100 else (None, "out_of_range")
                )
            self.seen["temperature"] = (temperature, self._temperature[1], now)
            self.seen["humidity"] = (humidity, self._humidity[1], now)
        return self._temperature if name == "temperature" else self._humidity


class PicoBricks(StoppedOutputs):
    """Keep the original bench profile available to existing callers."""

    def __init__(self, machine: "Machine", clock: "Callable[[], int]", relay: bool) -> None:
        pins = {"lamp": LAMP_PIN}
        if relay:
            pins["relay"] = RELAY_PIN
        super().__init__(machine, clock, pins)
        self._sensors = PicoBricksRead(machine, clock, legacy=True)

    def button_pressed(self) -> bool:
        return self._sensors.button_pressed()

    def read(self, name: str) -> "Reading":
        if name == "series_stop":
            return ("closed" if self._can_act() else "open"), None
        return self._sensors.read(name)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        """Request an admitted effect or drop the output immediately."""
        if ref == "lamp":
            duration = args.get("for_ms") if args else None
            on = type(duration) is int and 0 < duration <= LAMP_MAX_ON_MS
        elif ref == "relay":
            on = args is not None and args.get("on") is True
        else:
            raise KeyError(ref)
        self._outputs[ref].request(on and self._can_act())


class EnviroPlus:
    """Read the Pimoroni breakouts through their MicroPython drivers."""

    def __init__(self, machine: "Machine", clock: "Callable[[], int]") -> None:
        pin = machine.Pin
        self._button = pin(ENVIRO_BUTTON_PIN, pin.IN, pin.PULL_UP)
        i2c: PimoroniI2C = __import__("pimoroni_i2c")
        bme: BMEDriver = __import__("breakout_bme68x")
        ltr: LTRDriver = __import__("breakout_ltr559")
        bus = i2c.PimoroniI2C(sda=4, scl=5)
        self._bme: BME | None = None
        for address in (0x77, 0x76):
            try:
                self._bme = bme.BreakoutBME68X(bus, address=address)
            except (OSError, RuntimeError):
                continue
            break
        try:
            self._ltr = ltr.BreakoutLTR559(bus)
        except (OSError, RuntimeError):
            self._ltr = None
        self._clock = clock
        self._bme_next_ms = 0
        self._bme_values: dict[str, Reading] = {}

    def button_pressed(self) -> bool:
        return not self._button()

    def stop_closed(self) -> bool:
        return True

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        """Reject an attempt to drive a pin on the observe-only profile."""
        raise KeyError(ref)

    def read(self, name: str) -> "Reading":
        """Read environmental quantities in the manifest's units."""
        if name == "button":
            return self.button_pressed(), None
        if name == "illuminance":
            if self._ltr is None:
                return None, "no_response"
            try:
                reading = self._ltr.get_reading()
                if reading is None:
                    return None, "warming_up"
                value = reading[self._ltr.LUX]
            except (OSError, RuntimeError):
                return None, "no_response"
            return (value, None) if 0 <= value < float("inf") else (None, "out_of_range")
        if name not in BME_REFS:
            raise KeyError(name)
        now = self._clock()
        if now >= self._bme_next_ms:
            self._bme_next_ms = now + BME_PERIOD_MS
            self._bme_values = self._sample_bme()
        return self._bme_values[name]

    def _sample_bme(self) -> "dict[str, Reading]":
        if self._bme is None:
            return dict.fromkeys(BME_REFS, (None, "no_response"))
        try:
            temperature, pressure, humidity, gas, status, _, _ = self._bme.read()
        except (OSError, RuntimeError):
            return dict.fromkeys(BME_REFS, (None, "no_response"))
        if not status & 0x80:
            return dict.fromkeys(BME_REFS, (None, "warming_up"))
        values: dict[str, Reading] = {}
        ranges = {
            "temperature": (temperature, -40, 85),
            "pressure": (pressure, 30_000, 110_000),
            "humidity": (humidity, 0, 100),
            "gas_resistance": (gas, 0, float("inf")),
        }
        for name, (value, minimum, maximum) in ranges.items():
            values[name] = (
                (value, None)
                if minimum <= value <= maximum and value < float("inf")
                else (None, "out_of_range")
            )
        if status & 0x30 != 0x30:
            values["gas_resistance"] = None, "warming_up"
        return values


# The later PicoBricks carrier: pot on GP26, LDR on GP27, soil socket on GP28 and an SHTC3 on
# I2C0 (SDA GP4, SCL GP5). The motor driver at 0x22 shares that bus; nothing here names it.
POT_PIN = 26
SENSORS_SOIL_PINS = (SOIL_PIN,)  # GP26 and GP27 already carry the pot and the LDR.
SHTC3_ADDRESS = 0x70
SHTC3_SDA_PIN = 4
SHTC3_SCL_PIN = 5
SHTC3_FREQ = 100_000
SHTC3_TIMEOUT_US = 5_000  # A held bus fails one transfer fast instead of stalling the loop.
SHTC3_WAKE = b"\x35\x17"
SHTC3_MEASURE = b"\x78\x66"  # Normal mode, temperature first, no clock stretching.
SHTC3_SLEEP = b"\xb0\x98"
SHTC3_WAKE_MS = 1  # The datasheet gives at most 240 us to wake.
SHTC3_MEASURE_MS = 15  # The datasheet gives at most 12.1 ms for a normal-mode measurement.
SHTC3_PERIOD_MS = 2_000

if TYPE_CHECKING:
    from firmware.pico._types import SensorBus, SensorMachine

    Sample = tuple[float | None, str | None]


def shtc3_crc(data: "bytes | bytearray") -> int:
    """The SHTC3 word checksum: CRC-8, polynomial 0x31, initial value 0xFF."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class SHTC3:
    """Measure the carrier's SHTC3. Every transfer names `SHTC3_ADDRESS` and nothing else."""

    def __init__(self, bus: "SensorBus", wait_ms: "Callable[[int], None]") -> None:
        self._write = bus.writeto
        self._read_into = bus.readfrom_into
        self._wait_ms = wait_ms
        self._data = bytearray(6)

    def measure(self) -> "tuple[Sample, Sample]":
        """Wake, measure and sleep the sensor, then check each word's CRC."""
        data = self._data
        try:
            self._write(SHTC3_ADDRESS, SHTC3_WAKE)
            self._wait_ms(SHTC3_WAKE_MS)
            try:
                self._write(SHTC3_ADDRESS, SHTC3_MEASURE)
                self._wait_ms(SHTC3_MEASURE_MS)
                self._read_into(SHTC3_ADDRESS, data)
            finally:
                self._write(SHTC3_ADDRESS, SHTC3_SLEEP)
        except OSError:
            # A NACK or a held bus: neither word arrived.
            return (None, "no_response"), (None, "no_response")
        temperature: Sample = None, "fault"
        humidity: Sample = None, "fault"
        if shtc3_crc(data[0:2]) == data[2]:
            celsius = round(-45 + 175 * ((data[0] << 8) | data[1]) / 65536, 2)
            temperature = (celsius, None) if -40 <= celsius <= 125 else (None, "out_of_range")
        if shtc3_crc(data[3:5]) == data[5]:
            humidity = round(100 * ((data[3] << 8) | data[4]) / 65536, 2), None
        return temperature, humidity


class PicoBricksSensors(PicoBricksRead):
    """Read every passive sensor on the later carrier and drive nothing."""

    def __init__(
        self,
        machine: "SensorMachine",
        clock: "Callable[[], int]",
        wait_ms: "Callable[[int], None]",
        *,
        soil_pin: int = SOIL_PIN,
        soil_open_max: int = 0,
        soil_pull_down: bool = False,
    ) -> None:
        if soil_pin not in SENSORS_SOIL_PINS:
            raise ValueError("soil pin conflicts with the profile or is outside the Pico ADC pins")
        super().__init__(
            machine,
            clock,
            legacy=False,
            soil_pin=soil_pin,
            soil_open_max=soil_open_max,
            soil_pull_down=soil_pull_down,
        )
        self._light = machine.ADC(LIGHT_PIN)
        self._pot = machine.ADC(POT_PIN)
        pin = machine.Pin
        bus = machine.I2C(
            0,
            sda=pin(SHTC3_SDA_PIN, pin.IN),
            scl=pin(SHTC3_SCL_PIN, pin.IN),
            freq=SHTC3_FREQ,
            timeout=SHTC3_TIMEOUT_US,
        )
        self._shtc3 = SHTC3(bus, wait_ms)
        self._shtc3_next_ms = 0

    def read(self, name: str) -> "Reading":
        """Read a sensor or return the reason its value is missing."""
        if name == "pot_raw":
            reading: Reading
            try:
                value = self._pot.read_u16()
            except OSError:
                value, reading = None, (None, "no_response")
            else:
                reading = (value, None) if 0 <= value <= 65535 else (None, "out_of_range")
            self.seen[name] = (value, reading[1], self._clock())
            return reading
        if name not in ("temperature", "humidity"):
            return super().read(name)
        now = self._clock()
        if now >= self._shtc3_next_ms:
            self._shtc3_next_ms = now + SHTC3_PERIOD_MS
            temperature, humidity = self._shtc3.measure()
            self._temperature, self._humidity = temperature, humidity
            self.seen["temperature"] = (temperature[0], temperature[1], now)
            self.seen["humidity"] = (humidity[0], humidity[1], now)
        return self._temperature if name == "temperature" else self._humidity
