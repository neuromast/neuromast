"""Read one fresh simulated fact with a temporary simulator home."""

from pathlib import Path
from tempfile import TemporaryDirectory

import neuromast

with TemporaryDirectory() as home:
    facts = neuromast.observe(neuromast.Options(home=Path(home) / "sim"))
    soil = next(fact for fact in facts if fact["fact"] == "soil_raw")
    assert soil["state"] == "fresh" and soil["simulated"] is True
    print(soil["fact"], soil["value"], soil["state"], "simulated")
    print("producer:", soil["producer"])
