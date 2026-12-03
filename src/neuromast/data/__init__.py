"""The v0.5 schemas, registries and golden vectors, copied from design/v0.5 as package data."""

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
"""The package data folder: `schemas/`, `registry/` and `vectors/`."""
VECTORS = ROOT / "vectors"


def read_json(name: str) -> Any:
    """Load one packaged file, such as `schemas/refusal.schema.json` or `registry/rules.json`."""
    return json.loads(files(__name__).joinpath(name).read_text(encoding="utf-8"))
