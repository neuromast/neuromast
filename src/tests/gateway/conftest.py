"""Every rig a test opens is closed after it, so no database is left open."""

from collections.abc import Iterator

import pytest

from .rig import Rig


@pytest.fixture(autouse=True)
def close_rigs() -> Iterator[None]:
    """Close the rigs the test made."""
    yield
    while Rig.open:
        Rig.open.pop().close()
