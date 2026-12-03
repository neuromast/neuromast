"""The package's licence: `src/LICENSE` ships in the wheel and sdist, and matches the root one.

`scripts/check-wheel` builds both archives and checks what they hold.
"""

from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1]
ROOT_LICENSE = SRC.parent / "LICENSE"


def test_the_package_carries_a_licence_file() -> None:
    assert "Apache License" in (SRC / "LICENSE").read_text()


@pytest.mark.skipif(not ROOT_LICENSE.is_file(), reason="src/ stands alone: no root LICENSE")
def test_the_package_licence_is_the_root_licence() -> None:
    assert (SRC / "LICENSE").read_bytes() == ROOT_LICENSE.read_bytes()
