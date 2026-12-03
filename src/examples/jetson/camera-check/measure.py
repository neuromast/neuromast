"""Measure a V4L2 centre crop locally and write only the aggregate run record."""

import resource
import sys
import time
from importlib import import_module
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from benchmark import board_info, distribution, write  # noqa: E402

from neuromast.adapters.config import Obj, decode, digest, encode  # noqa: E402
from neuromast.workers.edge.capture import CaptureSettings, capture_series  # noqa: E402
from neuromast.workers.edge.live import Vision  # noqa: E402
from neuromast.workers.edge.model import Image, Model  # noqa: E402
from neuromast.workers.edge.worker import SAFE_DETECTION  # noqa: E402


class V4L2:
    def __init__(self, settings: CaptureSettings):
        self.cv2: Any = import_module("cv2")
        cv2 = self.cv2
        self.device: Any = cv2.VideoCapture("/dev/video0", cv2.CAP_V4L2)
        try:
            if not self.device.isOpened():
                raise OSError("unable to open V4L2 video capture")
            for property_id, value in (
                (cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*settings.fourcc)),
                (cv2.CAP_PROP_FRAME_WIDTH, settings.width),
                (cv2.CAP_PROP_FRAME_HEIGHT, settings.height),
                (cv2.CAP_PROP_FPS, settings.requested_fps),
                (cv2.CAP_PROP_BUFFERSIZE, 1),
            ):
                self.device.set(property_id, value)
            fourcc = int(self.device.get(cv2.CAP_PROP_FOURCC))
            self.format: Obj = {
                "backend": self.device.getBackendName(),
                "width": int(self.device.get(cv2.CAP_PROP_FRAME_WIDTH)),
                "height": int(self.device.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                "fourcc": "".join(chr(fourcc >> (8 * i) & 255) for i in range(4)),
                "reported_fps": self.device.get(cv2.CAP_PROP_FPS),
            }
            if self.format["backend"] != "V4L2" or (
                self.format["width"],
                self.format["height"],
            ) != (settings.width, settings.height):
                raise OSError("V4L2 negotiated unexpected capture dimensions or backend")
        except BaseException:
            self.close()
            raise

    def read(self) -> Image:
        ok, frame = self.device.read()
        if not ok or frame is None:
            raise OSError("V4L2 returned no video frame")
        rgb = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        return Image(width, height, rgb.tobytes())

    def close(self) -> None:
        self.device.release()


def main(assets: Path, output: Path) -> None:
    board = board_info(HERE)
    scenario = decode((HERE / "scenario.json").read_bytes())
    settings = CaptureSettings.read(scenario, SAFE_DETECTION)
    model = Model.read(HERE / "model.json")
    start = time.perf_counter_ns()
    detector = Vision(model, assets / "model", "detect", settings.labels)
    detector.load()
    cold_ms = (time.perf_counter_ns() - start) / 1e6
    start = time.perf_counter_ns()
    source = V4L2(settings)
    open_ms = (time.perf_counter_ns() - start) / 1e6
    result = capture_series(source, settings, detector)
    for key in ("capture_ms", "crop_and_detection_ms", "capture_plus_detection_ms"):
        result[key] = distribution(result[key])
    result |= {
        **board,
        "model": model.describe(),
        "scenario_digest": digest(encode(scenario)),
        "input_label": "real-run",
        "scene_owner_confirmed": False,
        "device": "/dev/video0",
        "negotiated_format": source.format,
        "crop": scenario["crop"],
        "retention_s": settings.privacy.retention_s,
        "open_configure_ms": open_ms,
        "cold_load_ms": cold_ms,
        "process_peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        "observed_fps": result["frames"] * 1000 / result["series_ms"],
    }
    output.mkdir(parents=True, exist_ok=True)
    write(output / "results.real.json", result)
    print(f"camera-check: {result['frames']} real frames, {result['observed_fps']:.2f} frames/s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
