"""The fixture device `nm-sim-plant@1.0.0`: a soil probe, a button, a cover and four outputs."""

from importlib.resources import files

from neuromast.contract.args import ArgValue
from neuromast.contract.canonical import digest

MANIFEST = files("neuromast.sim").joinpath("nm-sim-plant.manifest.json").read_bytes()
FW = digest(b"nm-sim-plant firmware 1.0.0\n")
OPEN = 0
"""The raw soil count of an unplugged probe; the Pico firmware reads 0 as an open circuit."""


def soil_count(text: str) -> int:
    """A `--soil` value: a raw count from 0 to 65535, or `open` for an unplugged probe."""
    count = OPEN if text == "open" else int(text)
    if not 0 <= count <= 65535:
        raise ValueError("the soil count runs from 0 to 65535, or is open")
    return count


class Plant:
    """The simulated board: what the sensors read now, and where each output stands."""

    def __init__(self) -> None:
        self.soil: int | None = 24718
        self.button = False
        self.cover = "closed"
        self.outputs: dict[str, dict[str, ArgValue] | None] = {}

    def read(self, name: str) -> tuple[int | bool | str | None, str | None]:
        """Return a fresh value, or `None` and the reason there is none (DC-25).

        As in `firmware/pico/boards.py`, a raw soil count of 0 is an open circuit.
        """
        if name == "soil_raw" and not self.soil:
            return None, "open_circuit"
        return {"soil_raw": self.soil, "button": self.button, "cover": self.cover}[name], None

    def drive(self, ref: str, args: dict[str, ArgValue] | None) -> None:
        """Set an output; `None` is its safe state."""
        self.outputs[ref] = args
