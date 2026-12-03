"""Check that the showcase coupon exercises the holder's complete bore."""

import re
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "hardware/plant-bookcase/pot-holder.scad"


def test_coupon_is_a_closed_ring_with_the_holder_bore() -> None:
    if not SOURCE.is_file():
        pytest.skip("The CAD source is outside the standalone src/ tree")
    scad = SOURCE.read_text()
    coupon = re.search(r"^module coupon\(\) \{(.*?)^\}", scad, re.MULTILINE | re.DOTALL)
    assert coupon is not None
    assert re.search(
        r"difference\(\)\s*\{\s*"
        r"cylinder\(d=insert_rim_d \+ 2 \* insert_seat, h=plate_thickness\);\s*"
        r"insert_bore\(\);\s*\}",
        coupon[1],
    ), "the coupon must subtract the holder bore from a full, plate-thickness cylinder"
    assert re.search(r"translate\(\[x, side \* pitch.y/2, 0\]\) insert_bore\(\);", scad)
    assert re.search(
        r"module insert_bore\(\) \{\s*translate\(\[0, 0, -eps\]\)\s*"
        r"cylinder\(d=insert_hole_d\(\), h=plate_thickness \+ 2 \* eps\);\s*\}",
        scad,
    )
