"""Prepare owner-scoped image inputs before dispatching to a model."""

import os
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

from neuromast.adapters.config import Obj
from neuromast.workers.camera import Rect

from .model import Image

# About 120 MB as RGB; refused from the header, before any pixel is decoded.
MAX_PIXELS = 40_000_000


@dataclass(frozen=True)
class Frame:
    image: Image
    captured_ms: int


@dataclass(frozen=True)
class Privacy:
    purpose: str
    crop: Rect
    mask: tuple[Rect, ...]
    retention_s: int

    @classmethod
    def read(cls, obj: Obj) -> "Privacy":
        if not {"purpose", "crop", "mask", "retention_s"} <= obj.keys():
            raise ValueError("image policy requires purpose, crop, mask and retention_s")
        purpose, keep = obj["purpose"], obj["retention_s"]
        if (
            not isinstance(purpose, str)
            or not purpose.strip()
            or type(keep) is not int
            or keep != 0
        ):
            raise ValueError("image workers require a purpose and zero frame retention")
        crop = Rect.parse(obj["crop"])
        mask = tuple(Rect.parse(rect) for rect in obj["mask"])
        if not mask or any(not rect.fits(crop.w, crop.h) for rect in mask):
            raise ValueError("mask must contain crop-relative rectangles")
        return cls(purpose, crop, mask, keep)

    def apply(self, raw: Image) -> Image:
        c = self.crop
        if (c.w, c.h) == (raw.width, raw.height):
            raise ValueError("crop must exclude part of the original frame")
        frame = raw.slice(c)
        pixels = bytearray(c.w * c.h * 3)
        for rect in self.mask:
            for y in range(rect.y, rect.y + rect.h):
                start = (y * c.w + rect.x) * 3
                end = start + rect.w * 3
                pixels[start:end] = frame.pixels[start:end]
        return Image(c.w, c.h, bytes(pixels))

    def covered(self, frame: Image, region: Rect) -> bool:
        visible = bytearray()
        for mask in self.mask:
            left, top = max(mask.x, region.x), max(mask.y, region.y)
            right, bottom = (
                min(mask.x + mask.w, region.x + region.w),
                min(mask.y + mask.h, region.y + region.h),
            )
            if left < right and top < bottom:
                visible.extend(frame.slice(Rect(left, top, right - left, bottom - top)).pixels)
        # Ignore masked pixels when checking for a flat obstruction or a dark view.
        return (
            not visible
            or max(visible) < 5
            or all(max(channel) - min(channel) < 5 for channel in (visible[i::3] for i in range(3)))
        )


def read_image(path: Path) -> tuple[Image, int]:
    """Read a regular image file and its timestamp from the same file descriptor."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("image source must be a regular file")
    try:
        pil = import_module("PIL.Image")
    except ImportError as exc:
        raise ValueError("reading an image file needs Pillow") from exc
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("image source must be a regular file")
        try:
            opened = pil.open(stream)
        except pil.DecompressionBombError as exc:
            raise ValueError("image exceeds the pixel bound") from exc
        with opened as original:
            if original.width * original.height > MAX_PIXELS:
                raise ValueError("image exceeds the pixel bound")
            rgb = original.convert("RGB")
            image = Image(rgb.width, rgb.height, rgb.tobytes())
        after = os.fstat(stream.fileno())
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            raise ValueError("image changed during capture")
        return image, before.st_mtime_ns


def regular_image(path: Path) -> Image:
    return read_image(path)[0]


def file_frames(path: Path, clock: Callable[[], int], *, static: bool) -> Callable[[], Frame]:
    """Use capture-file mtime for a feed, or decoder time for an offline static test image."""

    def read() -> Frame:
        image, mtime_ns = read_image(path)
        age_ms = (time.time_ns() - mtime_ns) // 1_000_000
        return Frame(image, clock() - (0 if static else age_ms))

    return read
