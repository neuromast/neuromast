"""Time an in-memory frame source and produce labels only from the configured crop."""

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from neuromast.adapters.config import Obj

from .model import Backend, Image, Input, Model
from .vision import Privacy


@dataclass(frozen=True)
class CaptureSettings:
    privacy: Privacy
    labels: tuple[str, ...]
    frames: int
    width: int
    height: int
    fourcc: str
    requested_fps: int

    @classmethod
    def read(cls, obj: Obj, allowed: frozenset[str]) -> "CaptureSettings":
        privacy = Privacy.read(obj)
        labels: tuple[str, ...] = tuple(obj.get("labels", ()))
        if not labels or len(set(labels)) != len(labels) or not set(labels) <= allowed:
            raise ValueError("invalid camera label allow-list")
        if (
            obj.get("device") != "/dev/video0"
            or (obj.get("frames"), obj.get("width"), obj.get("height")) != (50, 640, 480)
            or obj.get("fourcc") != "MJPG"
            or obj.get("requested_fps") != 30
        ):
            raise ValueError("unexpected camera timing configuration")
        crop = privacy.crop
        if (
            not crop.fits(640, 480)
            or crop.w == 640
            or crop.h == 480
            or (2 * crop.x + crop.w, 2 * crop.y + crop.h) != (640, 480)
        ):
            raise ValueError("camera input requires a centre crop")
        return cls(privacy, labels, 50, 640, 480, "MJPG", 30)


class FrameSource(Protocol):
    def read(self) -> Image: ...
    def close(self) -> None: ...


def capture_series(
    source: FrameSource,
    settings: CaptureSettings,
    detector: Backend,
    clock: Callable[[], int] = time.perf_counter_ns,
) -> Obj:
    counts: Counter[str] = Counter(dict.fromkeys(settings.labels, 0))
    capture_ms: list[float] = []
    detection_ms: list[float] = []
    combined_ms: list[float] = []
    series_start = clock()
    try:
        for _ in range(settings.frames):
            start = clock()
            frame = source.read()
            after_read = clock()
            if (frame.width, frame.height) != (settings.width, settings.height):
                raise ValueError("camera returned unexpected frame dimensions")
            crop = settings.privacy.apply(frame)
            del frame
            result = detector.infer(Input("crop", crop))
            del crop
            counts.update(item["label"] for item in result["detections"] if item["label"] in counts)
            after_detection = clock()
            capture_ms.append((after_read - start) / 1e6)
            detection_ms.append((after_detection - after_read) / 1e6)
            combined_ms.append((after_detection - start) / 1e6)
        return {
            "frames": len(capture_ms),
            "label_counts": dict(counts),
            "capture_ms": capture_ms,
            "crop_and_detection_ms": detection_ms,
            "capture_plus_detection_ms": combined_ms,
            "series_ms": (clock() - series_start) / 1e6,
        }
    finally:
        source.close()


class SyntheticCapture:
    """An in-memory source and fixed detector result for the scripted MCP client."""

    def __init__(self, model: Model, settings: CaptureSettings):
        self.model = model
        self.settings = settings

    def describe(self) -> Obj:
        return self.model.describe()

    def load(self) -> None:
        pass

    def infer(self, request: Input) -> Obj:
        if request.slot == "crop":
            return {"detections": [{"label": "cup", "score": 0.9}]}
        result = capture_series(self, self.settings, self)
        return {"frames": result["frames"], "label_counts": result["label_counts"]}

    def read(self) -> Image:
        width, height = self.settings.width, self.settings.height
        return Image(width, height, b"\x21\x43\x65" * width * height)

    def close(self) -> None:
        pass
