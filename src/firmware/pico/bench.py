"""Owner-confirmed, self-ending LED for the dry commissioning bench."""

from firmware.pico.boards import BENCH_CONFIRM_MS as BENCH_CONFIRM_MS
from firmware.pico.boards import LAMP_PIN, LocallyConfirmed
from firmware.pico.limits import LAMP_MAX_ON_MS

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

    from firmware.pico.boards import Machine


class BenchLED(LocallyConfirmed):
    """Use one local button press for at most one admitted pulse."""

    def __init__(self, machine: "Machine", clock: "Callable[[], int]") -> None:
        super().__init__(machine, clock, "lamp", LAMP_PIN)

    def drive(self, ref: str, args: "dict[str, int | bool | str] | None") -> None:
        duration = args.get("for_ms") if args else None
        self._request(ref, type(duration) is int and 0 < duration <= LAMP_MAX_ON_MS)
