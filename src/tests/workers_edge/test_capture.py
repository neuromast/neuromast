"""Drive the camera timing loop with in-memory synthetic images."""

from pathlib import Path

import pytest

from neuromast.adapters.config import Obj, decode
from neuromast.workers.edge.capture import CaptureSettings, capture_series
from neuromast.workers.edge.model import Image, Input
from neuromast.workers.edge.worker import SAFE_DETECTION

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "jetson" / "camera-check"


def settings(**changes: object) -> CaptureSettings:
    scenario = decode((SAMPLE / "scenario.json").read_bytes())
    return CaptureSettings.read(scenario | changes, SAFE_DETECTION)


class Frames:
    def __init__(self, image: Image):
        self.image = image
        self.count = 0
        self.closed = False

    def read(self) -> Image:
        assert not self.closed
        self.count += 1
        return self.image

    def close(self) -> None:
        self.closed = True


class Detector:
    def __init__(self, expected: Image):
        self.expected = expected
        self.calls = 0

    def load(self) -> None:
        pass

    def describe(self) -> Obj:
        return {}

    def infer(self, request: Input) -> Obj:
        assert request.slot == "crop" and request.data == self.expected
        self.calls += 1
        return {"detections": [{"label": "cup"}, {"label": "person"}, {"label": "unlisted"}]}


def test_camera_keeps_only_masked_centre_for_detector_and_allowlisted_totals() -> None:
    policy = settings(mask=[[0, 0, 1, 1]])
    pixels = bytearray(b"\x11\x22\x33" * 640 * 480)
    start = (120 * 640 + 160) * 3
    pixels[start : start + 3] = b"\x43\x65\x87"
    source = Frames(Image(640, 480, bytes(pixels)))
    detector = Detector(Image(320, 240, b"\x43\x65\x87" + bytes(320 * 240 * 3 - 3)))
    ticks = iter(range(0, 200_000_000, 1_000_000))
    observed = capture_series(source, policy, detector, ticks.__next__)
    assert source.closed and source.count == detector.calls == 50
    assert observed == {
        "frames": 50,
        "label_counts": {"bottle": 0, "cup": 50, "book": 0},
        "capture_ms": [1.0] * 50,
        "crop_and_detection_ms": [1.0] * 50,
        "capture_plus_detection_ms": [2.0] * 50,
        "series_ms": 151.0,
    }


def test_capture_releases_after_invalid_frame() -> None:
    image = Image(1, 1, bytes(3))
    source, detector = Frames(image), Detector(image)
    with pytest.raises(ValueError, match="frame dimensions"):
        capture_series(source, settings(), detector)
    assert source.closed and detector.calls == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"labels": ["person"]},
        {"device": "/dev/video1"},
        {"crop": [0, 0, 640, 480]},
        {"retention_s": 1},
    ],
)
def test_camera_rejects_configuration_outside_the_timing_check(changes: Obj) -> None:
    with pytest.raises(ValueError):
        settings(**changes)
