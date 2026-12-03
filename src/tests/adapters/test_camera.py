"""Camera checks with recorded frames and an injected OpenCV capture."""

import base64
from pathlib import Path
from types import ModuleType

import pytest

from neuromast.adapters.config import Obj, digest, encode, validator
from neuromast.adapters.stdio import Refusal
from neuromast.workers.camera import (
    Calibration,
    Frame,
    OpenCVCamera,
    RecordedFrames,
    compare_empty,
    frame_source,
    load_camera,
)


def config(tmp: Path) -> Path:
    ref = Frame(10, 5, bytes([100]) * 50)
    (tmp / "empty.pgm").write_bytes(ref.pgm())
    (tmp / "frames").mkdir()
    (tmp / "cal.json").write_bytes(
        encode(
            {
                "crop": [1, 1, 8, 3],
                "mask": [[0, 0, 7, 3]],
                "empty": "empty.pgm",
                "regions": {"left": [0, 0, 3, 3], "right": [3, 0, 3, 3]},
                "min_cov": 0.8,
                "delta": 30,
                "ttl_s": 2,
                "purpose": "Monitor tray pockets",
                "indicator": True,
            }
        )
    )
    path = tmp / "config.json"
    path.write_bytes(
        encode(
            {
                "thing": "urn:nm:thing:0123456789abcdef",
                "launched_by": "driver_host",
                "config": {"camera": "", "frames": "frames", "calibration": "cal.json"},
            }
        )
    )
    return path


def test_mask_coverage_capture_and_expiry(tmp_path: Path) -> None:
    path = config(tmp_path)
    pixels = bytearray([251] * 50)
    for y in (1, 2, 3):
        pixels[y * 10 + 1 : y * 10 + 8] = b"d" * 7
    pixels[21:24] = b"\xc8" * 3  # Visible object inside the left pocket.
    pixels[14:16] = b"\x1f" * 2  # A hand obscures the right pocket's calibrated rim.
    raw = Frame(10, 5, bytes(pixels))
    frames = tmp_path / "frames"
    (frames / "01.pgm").write_bytes(raw.pgm())
    (frames / "02.pgm").write_bytes(Frame(10, 5, bytes(50)).pgm())
    (frames / "03.pgm").write_bytes(Frame(10, 5, bytes([100] * 50)).pgm())
    camera = load_camera(path)
    seen: list[bytes] = []

    def detector(data: bytes, empty: bytes, delta: int) -> tuple[str, float]:
        seen.append(data)
        return compare_empty(data, empty, delta)

    camera.detector = detector
    now = [8000]
    camera.clock = camera.handles.clock = lambda: now[0]
    sample = camera.read({"refs": ["tray", "tray_frame", "lens"]})
    assert validator("methods", "#/$defs/samples").is_valid(sample)
    left, right = sample["claims"][0]["items"]
    assert left == {"region": "left", "cls": "occupied", "score": 1.0, "cov": 1.0}
    assert right == {"region": "right", "why": "occluded", "cov": 1 / 3}
    assert seen == [b"\xc8" * 3]
    capture = sample["captures"][0]
    assert "b64" not in capture and capture["expires"] == 10000
    request: Obj = {"handle": capture["handle"], "part": 0}
    data = base64.b64decode(camera.read(request)["b64"], validate=True)
    assert data == camera.cal.masked(raw).pgm()
    assert (
        b"\xfb" not in data and digest(data) == capture["digest"] and len(data) == capture["bytes"]
    )
    covered = camera.read({"refs": ["tray", "lens"]})
    assert covered["unknown"] == [{"n": "tray", "why": "blind"}]
    assert covered["pack"] == [{"n": "lens", "vs": "covered"}]
    empty = camera.read({"refs": ["tray"]})
    assert all(i["cls"] == "empty" for i in empty["claims"][0]["items"])
    now[0] = 10000
    with pytest.raises(Refusal, match="expired"):
        camera.read(request)
    assert not camera.handles.blobs
    assert camera.read({"refs": ["tray"]})["unknown"] == [{"n": "tray", "why": "no_response"}]


def test_calibration_and_frame_size_fail_closed(tmp_path: Path) -> None:
    cam = load_camera(config(tmp_path))
    (tmp_path / "small.pgm").write_bytes(Frame(3, 3, bytes(9)).pgm())
    # Changed geometry invalidates the whole sample, including capture.
    (tmp_path / "small.pgm").rename(tmp_path / "frames" / "small.pgm")
    cam.source = RecordedFrames(tmp_path / "frames")
    assert len(cam.read({"refs": ["tray", "tray_frame", "lens"]})["unknown"]) == 3
    with pytest.raises(ValueError):
        Calibration.load(
            {
                "crop": [1, 1, 4, 4],
                "mask": [[-1, 0, 9, 9]],
                "regions": {"p": [0, 0, 1, 4]},
                "min_cov": 0.8,
                "delta": 30,
            }
        )


def test_opencv_and_recorded_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def missing(name: str) -> ModuleType:
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr("neuromast.workers.camera.import_module", missing)
    assert isinstance(frame_source("/dev/video0", tmp_path), RecordedFrames)

    class Gray:
        shape = (2, 3)

        def tobytes(self) -> bytes:
            return b"abcdef"

    class Capture:
        released = False

        def isOpened(self) -> bool:
            return True

        def read(self) -> tuple[bool, Gray]:
            return True, Gray()

        def release(self) -> None:
            self.released = True

    capture = Capture()

    class Cv:
        COLOR_BGR2GRAY = 6

        def VideoCapture(self, device: str) -> Capture:
            assert device == "/dev/video0"
            return capture

        def cvtColor(self, matrix: Gray, code: int) -> Gray:
            assert code == self.COLOR_BGR2GRAY
            return matrix

    def fake_cv(name: str) -> Cv:
        assert name == "cv2"
        return Cv()

    monkeypatch.setattr("neuromast.workers.camera.import_module", fake_cv)
    cam = frame_source("/dev/video0", tmp_path)
    assert isinstance(cam, OpenCVCamera)
    assert cam.read() == Frame(3, 2, b"abcdef")
    cam.close()
    assert capture.released
