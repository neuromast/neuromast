"""A scripted two-pocket comparison scene built in memory from a public image."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from neuromast.adapters.config import Config, Obj, digest, read_only
from neuromast.workers.camera import Calibration, Camera, Frame, Rect

from .model import Image
from .vision import Privacy


def cosine_distance(current: Sequence[float], reference: Sequence[float]) -> float:
    if len(current) != len(reference):
        raise ValueError("shelf embedding sizes differ")
    scale = math.hypot(*current) * math.hypot(*reference)
    if not scale:
        raise ValueError("zero shelf embedding")
    cosine = math.fsum(a * b for a, b in zip(current, reference, strict=True)) / scale
    return 1 - max(-1.0, min(1.0, cosine))


@dataclass(frozen=True)
class OneFrame:
    frame: Frame

    def read(self) -> Frame:
        return self.frame

    def close(self) -> None:
        pass


def empty_scene(crop: Rect) -> Image:
    width, height = crop.w + 2 * crop.x, crop.h + 2 * crop.y
    pixels = bytes(
        118 + (y // 4 + x // 4) % 3 * 5 for y in range(height) for x in range(width) for _ in "rgb"
    )
    return Image(width, height, pixels)


def scripted_scene(public: Image, empty: Image, crop: Rect, occupied: Rect) -> Image:
    """Place the public photo inside the right pocket, leaving its rim visible."""
    pixels = bytearray(empty.pixels)
    for y in range(occupied.h - 2):
        for x in range(occupied.w - 4):
            source = (y * public.height // (occupied.h - 2)) * public.width
            source += x * public.width // (occupied.w - 4)
            target = (crop.y + occupied.y + y + 1) * empty.width
            target += crop.x + occupied.x + x + 2
            pixels[target * 3 : target * 3 + 3] = public.pixels[source * 3 : source * 3 + 3]
    return Image(empty.width, empty.height, bytes(pixels))


def pixel_baseline(actual: Image, empty: Image, privacy: Privacy, regions: dict[str, Rect]) -> Obj:
    def gray(frame: Image) -> Frame:
        rgb = frame.pixels
        return Frame(
            frame.width,
            frame.height,
            bytes(
                (299 * rgb[i] + 587 * rgb[i + 1] + 114 * rgb[i + 2]) // 1000
                for i in range(0, len(rgb), 3)
            ),
        )

    min_coverage = 0.75
    ref = gray(empty)
    camera_digest = digest(ref.pgm())
    calibration = Calibration(privacy.crop, privacy.mask, regions, min_coverage, 20)
    config = Config("urn:nm:thing:0000000000000001", "driver_host", {}, {}, {})
    site: Obj = {
        "camera": {
            "purpose": privacy.purpose,
            "mask": "scripted tray rectangles",
            "retention_s": privacy.retention_s,
            "indicator": True,
        }
    }
    install = read_only(
        config,
        {
            "title": "Scripted pixel comparison",
            "version": {"model": "tray-compare@0.1.0"},
            "properties": {
                "tray": {
                    "type": "object",
                    "nm:type": "detect",
                    "nm:kind": "inferred",
                    "nm:fresh": {"period_s": 1, "max_age_s": 2},
                    "nm:detect": {
                        "regions": list(regions),
                        "classes": ["empty", "occupied"],
                        "min_cov": min_coverage,
                        "model": camera_digest,
                    },
                },
                "tray_frame": {
                    "type": "object",
                    "nm:type": "capture",
                    "nm:capture": {
                        "media": "image/x-portable-graymap",
                        "max_bytes": 1,
                        "ttl_s": 1,
                        "masked": True,
                    },
                },
            },
        },
        camera_digest,
        {"tray": site, "tray_frame": site},
    )
    reading = Camera(install, OneFrame(gray(actual)), calibration, ref).samples(["tray"])
    return {
        "kind": "inferred",
        "model": camera_digest,
        "items": reading["claims"][0]["items"] if "claims" in reading else [],
    }
