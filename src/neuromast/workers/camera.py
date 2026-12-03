"""Serve fixed-region tray observations and masked grayscale captures over stdio."""

import argparse
import errno
import math
import os
import platform
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol

from neuromast.adapters.config import Config, Installation, Obj, decode, digest, encode, read_only
from neuromast.adapters.stdio import MASK, Node, serve


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @classmethod
    def parse(cls, values: list[int]) -> "Rect":
        if len(values) != 4 or any(type(n) is not int for n in values):
            raise ValueError("rectangle needs integer x,y,width,height")
        rect = cls(*values)
        if min(rect.x, rect.y) < 0 or min(rect.w, rect.h) < 1:
            raise ValueError("invalid rectangle")
        return rect

    def fits(self, width: int, height: int) -> bool:
        return self.x + self.w <= width and self.y + self.h <= height


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        if min(self.width, self.height) < 1 or len(self.pixels) != self.width * self.height:
            raise ValueError("incomplete frame")

    def pgm(self) -> bytes:
        return f"P5\n{self.width} {self.height}\n255\n".encode() + self.pixels

    @classmethod
    def load(cls, path: Path) -> "Frame":
        """Read a single 8-bit binary Netpbm grayscale image."""
        raw = path.read_bytes()
        header = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255(?:\r\n|\s)", raw)
        if not header:
            raise ValueError("expected an 8-bit P5 frame")
        return cls(int(header[1]), int(header[2]), raw[header.end() :])


class FrameSource(Protocol):
    def read(self) -> Frame: ...
    def close(self) -> None: ...


class RecordedFrames:
    def __init__(self, directory: Path):
        self.paths: Iterator[Path] = iter(sorted(directory.glob("*.pgm")))

    def read(self) -> Frame:
        path = next(self.paths, None)
        if path is None:
            raise EOFError
        return Frame.load(path)

    def close(self) -> None:
        pass


class OpenCVCamera:
    def __init__(self, device: str, *, cv: Any = None):
        self.device = device
        self.capture: Any = None
        self.cv: Any = cv

    def _open(self) -> None:
        if self.cv is None:
            self.cv = import_module("cv2")
        capture = self.cv.VideoCapture(self.device)
        if not capture.isOpened():
            capture.release()
            if self.device.startswith("/dev/"):
                # A failed OpenCV open has no errno. Ask the OS for a reproducible cause.
                os.close(os.open(self.device, os.O_RDWR | os.O_NONBLOCK))
            raise EOFError("the configured backend did not start a stream")
        self.capture = capture

    def read(self) -> Frame:
        if self.capture is None:
            self._open()
        capture = self.capture
        assert capture is not None
        ok, bgr = capture.read()
        if not ok:
            self.close()
            raise EOFError("camera supplied no frame")
        gray = self.cv.cvtColor(bgr, self.cv.COLOR_BGR2GRAY)
        height, width = gray.shape
        return Frame(width, height, gray.tobytes())

    def close(self) -> None:
        if self.capture is not None:
            self.capture.release()
            self.capture = None


def frame_source(device: str, recorded: Path) -> FrameSource:
    if device:
        try:
            return OpenCVCamera(device, cv=import_module("cv2"))
        except ModuleNotFoundError as error:
            if error.name != "cv2":
                raise
    return RecordedFrames(recorded)


def capture_reason(error: Exception) -> str:
    """Map capture failures to the draft's device sample reason vocabulary."""
    if isinstance(error, OSError):
        if isinstance(error, FileNotFoundError) or error.errno in (errno.ENXIO, errno.ENODEV):
            return "open_circuit"
        if isinstance(error, PermissionError):
            return "fault"
        if error.errno == errno.EBUSY:
            return "warming_up"
    return "no_response"


@dataclass(frozen=True)
class Calibration:
    crop: Rect
    mask: tuple[Rect, ...]  # Allowed rectangles, relative to the crop.
    regions: dict[str, Rect]
    min_cov: float
    delta: int

    @classmethod
    def load(cls, obj: Obj) -> "Calibration":
        crop = Rect.parse(obj["crop"])
        mask = tuple(Rect.parse(r) for r in obj["mask"])
        regions = {key: Rect.parse(r) for key, r in obj["regions"].items()}
        min_cov = obj["min_cov"]
        delta = obj["delta"]
        if (
            not mask
            or not regions
            or not 0 < min_cov <= 1
            or type(delta) is not int
            or not 1 <= delta <= 254
            or any(not r.fits(crop.w, crop.h) for r in (*mask, *regions.values()))
            or any(r.h < 3 for r in regions.values())
        ):
            raise ValueError("invalid crop-relative mask, regions or thresholds")
        return cls(crop, mask, regions, min_cov, delta)

    def masked(self, raw: Frame) -> Frame:
        c = self.crop
        if not c.fits(raw.width, raw.height):
            raise ValueError("calibrated crop is outside the frame")
        pixels = bytearray(c.w * c.h)
        for r in self.mask:
            for y in range(r.y, r.y + r.h):
                src = (c.y + y) * raw.width + c.x + r.x
                dst = y * c.w + r.x
                pixels[dst : dst + r.w] = raw.pixels[src : src + r.w]
        return Frame(c.w, c.h, bytes(pixels))


Detector = Callable[[bytes, bytes, int], tuple[str, float]]


def compare_empty(pixels: bytes, empty: bytes, delta: int) -> tuple[str, float]:
    """Classify the visible interior by the fraction changed from the empty tray."""
    changed = sum(abs(a - b) >= delta for a, b in zip(pixels, empty, strict=True)) / len(pixels)
    return ("occupied", changed) if changed >= 0.25 else ("empty", 1 - changed)


class Camera(Node):
    def __init__(
        self,
        install: Installation,
        source: FrameSource,
        calibration: Calibration,
        empty: Frame,
        detector: Detector = compare_empty,
        *,
        clock: Callable[[], int] | None = None,
    ):
        super().__init__(install, clock=clock)
        self.source = source
        self.cal = calibration
        self.empty = calibration.masked(empty)
        self.size = (empty.width, empty.height)
        mask = Frame(empty.width, empty.height, b"\xff" * (empty.width * empty.height))
        self.visible = calibration.masked(mask).pixels
        self.detector = detector
        props = install.installed["properties"]
        self.detect: Obj = props["tray"]["nm:detect"]
        self.capture: Obj = props["tray_frame"]["nm:capture"]
        if (
            self.detect["regions"] != list(calibration.regions)
            or self.detect["min_cov"] != calibration.min_cov
            or self.capture["media"] != "image/x-portable-graymap"
            or not self.capture["masked"]
        ):
            raise ValueError("camera calibration and installed sheet disagree")

    def item(self, frame: Frame, name: str, region: Rect) -> Obj:
        # Empty-reference strips at the top and bottom of each pocket measure visibility.
        pixels, reference = bytearray(), bytearray()
        for x in range(region.x, region.x + region.w):
            column = range(
                region.y * frame.width + x, (region.y + region.h) * frame.width + x, frame.width
            )
            if any(
                not self.visible[i]
                or frame.pixels[i] < 5
                or abs(frame.pixels[i] - self.empty.pixels[i]) >= self.cal.delta
                for i in (column[0], column[-1])
            ):
                continue
            for i in column[1:-1]:
                if self.visible[i]:
                    pixels.append(frame.pixels[i])
                    reference.append(self.empty.pixels[i])
        cov = len(pixels) / (region.w * (region.h - 2))
        if cov < self.cal.min_cov:
            return {"region": name, "cov": cov, "why": "occluded"}
        label, score = self.detector(bytes(pixels), bytes(reference), self.cal.delta)
        if label not in self.detect["classes"] or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("invalid detector output")
        return {"region": name, "cls": label, "score": score, "cov": cov}

    def samples(self, refs: list[str]) -> Obj:
        try:
            raw = self.source.read()
            if (raw.width, raw.height) != self.size:
                raise ValueError("calibrated frame size changed")
            frame = self.cal.masked(raw)
        except (OSError, ValueError, EOFError, ImportError) as error:
            return {
                "pack": [],
                "unknown": [{"n": ref, "why": capture_reason(error)} for ref in refs],
            }
        tick = self.clock() & MASK
        blind = max(frame.pixels) < 5
        out: Obj = {"pack": []}
        for ref in refs:
            if ref == "lens":
                out["pack"].append({"n": ref, "vs": "covered" if blind else "clear"})
            elif ref == "tray" and not blind:
                items = [self.item(frame, name, r) for name, r in self.cal.regions.items()]
                out["claims"] = [
                    {"n": ref, "frame": tick, "model": self.detect["model"], "items": items}
                ]
            elif ref == "tray_frame":
                data = frame.pgm()
                if len(data) <= self.capture["max_bytes"]:
                    blob = self.handles.put(
                        data, self.capture["media"], self.capture["ttl_s"] * 1000
                    )
                    out["captures"] = [{"n": ref, **blob, "frame": tick}]
                else:
                    out.setdefault("unknown", []).append({"n": ref, "why": "out_of_range"})
            else:
                out.setdefault("unknown", []).append(
                    {"n": ref, "why": "blind" if ref == "tray" else "no_response"}
                )
        return out

    def health(self) -> Obj:
        info = super().health()
        memory = Path("/proc/meminfo")
        if memory.exists():
            free = re.search(r"^MemAvailable:\s+(\d+)", memory.read_text(), re.MULTILINE)
            if free:
                board = Path("/proc/device-tree/model")
                info["compute"] = {
                    "board": board.read_text().rstrip("\0")
                    if board.exists()
                    else platform.machine(),
                    "os": platform.platform(),
                    "ram_free_mb": int(free[1]) // 1024,
                    "runtimes": {"python": platform.python_version()},
                }
        return info


def load_camera(path: Path) -> Camera:
    config = Config.load(
        path, {"camera": "string", "frames": "string", "calibration": "string"}, output=False
    )
    cal_file = path.parent / config.values["calibration"]
    obj = decode(cal_file.read_bytes())
    cal = Calibration.load(obj)
    empty = Frame.load(cal_file.parent / obj["empty"])
    fw = digest(Path(__file__).read_bytes())
    model = digest(
        encode([fw, obj["delta"], obj["crop"], obj["mask"], obj["regions"]])
        + cal.masked(empty).pgm()
    )
    fresh = {"period_s": 1, "max_age_s": 2}
    props: Obj = {
        "tray": {
            "type": "object",
            "nm:type": "detect",
            "nm:kind": "inferred",
            "nm:fresh": fresh,
            "nm:detect": {
                "regions": list(cal.regions),
                "classes": ["empty", "occupied"],
                "min_cov": cal.min_cov,
                "model": model,
            },
        },
        "tray_frame": {
            "type": "object",
            "nm:type": "capture",
            "nm:capture": {
                "media": "image/x-portable-graymap",
                "max_bytes": cal.crop.w * cal.crop.h + 64,
                "ttl_s": obj["ttl_s"],
                "masked": True,
            },
        },
        "lens": {"type": "string", "nm:type": "state", "nm:kind": "measured", "nm:fresh": fresh},
    }
    for cap in props.values():
        cap["readOnly"] = True
    site = {
        "camera": {
            "purpose": obj["purpose"],
            "mask": "calibrated tray rectangles",
            "retention_s": obj["ttl_s"],
            "indicator": obj["indicator"],
        }
    }
    install = read_only(
        config,
        {
            "title": "Calibrated tray camera",
            "version": {"model": "tray-compare@0.1.0"},
            "properties": props,
        },
        fw,
        {"tray": site, "tray_frame": site},
    )
    source = frame_source(config.values["camera"], path.parent / config.values["frames"])
    return Camera(install, source, cal, empty)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    camera = load_camera(parser.parse_args().config)
    try:
        serve(camera)
    finally:
        camera.source.close()


if __name__ == "__main__":
    main()
