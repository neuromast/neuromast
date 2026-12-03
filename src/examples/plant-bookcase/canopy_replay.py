"""Write one scripted RGB frame and a replay configuration into a new scratch directory."""

import argparse
from pathlib import Path

from neuromast.adapters.config import decode, encode
from neuromast.workers.camera import Rect
from neuromast.workers.canopy import RGB, Mark, Profile, RGBFrame


def make_replay(folder: Path) -> None:
    folder.mkdir(parents=True)
    (folder / "replay").mkdir()
    calibration = Path(__file__).with_name("canopy-profile-scripted.json").read_bytes()
    (folder / "calibration.json").write_bytes(calibration)
    (folder / "config.json").write_bytes(
        encode(
            {
                "thing": "urn:nm:thing:0123456789abcdef",
                "launched_by": "driver_host",
                "config": {"mode": "replay", "source": "replay", "calibration": "calibration.json"},
            }
        )
    )
    profile = Profile.parse(decode(calibration))
    width, height = profile.size
    pixels = bytearray(bytes((110, 140, 90)) * (width * height))

    def paint(rect: Rect, rgb: RGB) -> None:
        for y in range(rect.y, rect.y + rect.h):
            start = 3 * (y * width + rect.x)
            pixels[start : start + 3 * rect.w] = bytes(rgb) * rect.w

    def paint_mark(mark: Mark) -> None:
        paint(mark.rect, mark.rgb)

    for mark in (profile.neutral, *profile.registration):
        paint_mark(mark)
    for pot, green in zip(profile.pots.values(), (3, 5, 0, 10), strict=True):
        for mark in (*pot.marks, *pot.rim):
            paint_mark(mark)
        (inner,) = pot.inner
        for i in range(inner.w * inner.h):
            paint(
                Rect(inner.x + i % inner.w, inner.y + i // inner.w, 1, 1),
                (35, 155, 45) if i < green else profile.soil[0],
            )
    (folder / "replay" / "0001.ppm").write_bytes(RGBFrame(width, height, bytes(pixels)).ppm())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="a new scratch directory")
    make_replay(parser.parse_args().folder)
