"""Read-only canopy measurement from fixed RGB regions on a local camera."""

import argparse
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Protocol

from neuromast.adapters.config import Config, Obj, decode, digest, encode, read_only
from neuromast.adapters.stdio import MASK, Node, serve
from neuromast.workers.camera import Rect

RGB = tuple[int, int, int]
MEDIA = "image/x-portable-pixmap"


@dataclass(frozen=True)
class RGBFrame:
    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        if min(self.width, self.height) < 1 or len(self.pixels) != 3 * self.width * self.height:
            raise ValueError("incomplete RGB frame")

    @classmethod
    def load(cls, path: Path) -> "RGBFrame":
        raw = path.read_bytes()
        header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255(?:\r\n|\s)", raw)
        if header is None:
            raise ValueError("expected an 8-bit P6 frame")
        return cls(int(header[1]), int(header[2]), raw[header.end() :])

    def ppm(self) -> bytes:
        return f"P6\n{self.width} {self.height}\n255\n".encode() + self.pixels

    def patch(self, rect: Rect) -> bytes:
        start = 3 * (rect.y * self.width + rect.x)
        stride = 3 * self.width
        return b"".join(
            self.pixels[offset : offset + 3 * rect.w]
            for offset in range(start, start + rect.h * stride, stride)
        )


class RGBSource(Protocol):
    def read(self) -> RGBFrame: ...


class Replay:
    def __init__(self, folder: Path):
        self.paths: Iterator[Path] = iter(sorted(folder.glob("*.ppm")))

    def read(self) -> RGBFrame:
        path = next(self.paths, None)
        if path is None:
            raise EOFError
        return RGBFrame.load(path)


class Webcam:
    """Open the selected V4L2 device per sample to avoid buffered frames from an earlier read."""

    def __init__(self, device: str, size: tuple[int, int]):
        if not device.startswith("/dev/") or ".." in Path(device).parts:
            raise ValueError("live source must be a local /dev/ video device")
        self.device = device
        self.size = size
        self.cv = import_module("cv2")

    def read(self) -> RGBFrame:
        capture = None
        try:
            capture = self.cv.VideoCapture(self.device, self.cv.CAP_V4L2)
            if not capture.isOpened():
                raise OSError("camera open failed")
            capture.set(self.cv.CAP_PROP_FRAME_WIDTH, self.size[0])
            capture.set(self.cv.CAP_PROP_FRAME_HEIGHT, self.size[1])
            ok, bgr = capture.read()
            if not ok:
                raise OSError("camera read failed")
            rgb = self.cv.cvtColor(bgr, self.cv.COLOR_BGR2RGB)
        except (OSError, self.cv.error) as exc:
            raise OSError("camera unavailable") from exc
        finally:
            if capture is not None:
                capture.release()
        height, width, _ = rgb.shape
        return RGBFrame(width, height, rgb.tobytes())


def _channel(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError("expected an 8-bit channel value")
    return value


def _rgb(channels: list[int]) -> RGB:
    red, green, blue = channels
    return _channel(red), _channel(green), _channel(blue)


def _near(pixel: RGB, color: RGB, tolerance: int) -> bool:
    return (
        abs(pixel[0] - color[0]) <= tolerance
        and abs(pixel[1] - color[1]) <= tolerance
        and abs(pixel[2] - color[2]) <= tolerance
    )


def _pixels(data: bytes) -> Iterator[RGB]:
    channels = iter(data)
    return zip(channels, channels, channels, strict=True)


@dataclass(frozen=True)
class Mark:
    rect: Rect
    rgb: RGB

    @classmethod
    def parse(cls, obj: Obj) -> "Mark":
        return cls(Rect.parse(obj["rect"]), _rgb(obj["rgb"]))

    def visible(self, frame: RGBFrame, tolerance: int) -> bool:
        return all(_near(pixel, self.rgb, tolerance) for pixel in _pixels(frame.patch(self.rect)))


@dataclass(frozen=True)
class Pot:
    inner: tuple[Rect, ...]
    marks: tuple[Mark, ...]
    rim: tuple[Mark, ...]

    @classmethod
    def parse(cls, obj: Obj) -> "Pot":
        return cls(
            tuple(Rect.parse(r) for r in obj["inner"]),
            tuple(Mark.parse(m) for m in obj["marks"]),
            tuple(Mark.parse(m) for m in obj["rim"]),
        )


@dataclass(frozen=True)
class Score:
    percent: float | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Observation:
    scores: dict[str, Score]
    evidence: RGBFrame | None = None


@dataclass(frozen=True)
class Profile:
    size: tuple[int, int]
    crop: Rect
    neutral: Mark
    registration: tuple[Mark, ...]
    pots: dict[str, Pot]
    mark_tolerance: int
    soil: tuple[RGB, ...]
    soil_tolerance: int
    green_min: int
    green_excess: int

    @classmethod
    def parse(cls, obj: Obj) -> "Profile":
        width, height = obj["frame_size"]
        profile = cls(
            (width, height),
            Rect.parse(obj["crop"]),
            Mark.parse(obj["neutral"]),
            tuple(Mark.parse(m) for m in obj["registration"]),
            {ref: Pot.parse(pot) for ref, pot in obj["pots"].items()},
            _channel(obj["mark_tolerance"]),
            tuple(_rgb(c) for c in obj["soil_rgb"]),
            _channel(obj["soil_tolerance"]),
            _channel(obj["green_min"]),
            _channel(obj["green_excess"]),
        )
        profile.validate()
        return profile

    def validate(self) -> None:
        if (
            any(type(value) is not int or value < 1 for value in self.size)
            or not self.crop.fits(*self.size)
            or len(self.registration) < 2
            or not self.pots
            or not self.soil
            or not self.green_min
            or not self.green_excess
            or min(self.neutral.rgb) <= self.mark_tolerance
        ):
            raise ValueError("invalid canopy geometry, neutral reference or colour thresholds")
        for ref, pot in self.pots.items():
            if ref == "canopy_frame" or not pot.inner or not pot.marks or not pot.rim:
                raise ValueError("each fixed pot needs an inner mask, marks and rim patches")
        regions = list(self._regions())
        for index, rect in enumerate(regions):
            if (
                not rect.fits(self.crop.x + self.crop.w, self.crop.y + self.crop.h)
                or rect.x < self.crop.x
                or rect.y < self.crop.y
            ):
                raise ValueError("canopy patch outside the crop")
            if any(
                rect.x < other.x + other.w
                and other.x < rect.x + rect.w
                and rect.y < other.y + other.h
                and other.y < rect.y + rect.h
                for other in regions[:index]
            ):
                raise ValueError("overlapping canopy patches")

    def _regions(self) -> Iterator[Rect]:
        yield self.neutral.rect
        yield from (mark.rect for mark in self.registration)
        for pot in self.pots.values():
            yield from pot.inner
            yield from (mark.rect for mark in (*pot.marks, *pot.rim))

    def _registered(self, frame: RGBFrame) -> bool:
        return all(mark.visible(frame, self.mark_tolerance) for mark in self.registration)

    def review_frame(self, frame: RGBFrame) -> RGBFrame | None:
        """Show registered areas for local labelling even when a score was rejected."""
        if (frame.width, frame.height) != self.size or not self._registered(frame):
            return None
        return self._masked([(rect, frame.patch(rect)) for rect in self._regions()])

    def _score(self, patches: tuple[bytes, ...]) -> Score:
        green_pixels = 0
        for data in patches:
            for pixel in _pixels(data):
                red, green, blue = pixel
                if green >= self.green_min and green - max(red, blue) >= self.green_excess:
                    green_pixels += 1
                elif not any(_near(pixel, soil, self.soil_tolerance) for soil in self.soil):
                    return Score(reason="interior_obscured")
        whole_area = sum(len(data) // 3 for data in patches)
        return Score(percent=100 * green_pixels / whole_area)

    def observe(self, frame: RGBFrame, *, evidence: bool = False) -> Observation:
        if (frame.width, frame.height) != self.size:
            return self.unknown("frame_size_changed")
        if max(frame.patch(self.neutral.rect)) < min(self.neutral.rgb) - self.mark_tolerance:
            return self.unknown("dark")
        if not self._registered(frame):
            return self.unknown("registration_changed")
        if not self.neutral.visible(frame, self.mark_tolerance):
            return self.unknown("lighting_changed")

        scores: dict[str, Score] = {}
        allowed: list[tuple[Rect, bytes]] = []
        for ref, pot in self.pots.items():
            if not all(mark.visible(frame, self.mark_tolerance) for mark in pot.marks):
                scores[ref] = Score(reason="pot_missing_or_moved")
            elif not all(mark.visible(frame, self.mark_tolerance) for mark in pot.rim):
                scores[ref] = Score(reason="rim_obscured")
            else:
                # Only pass bytes from allowed inner areas into the colour scorer.
                patches = tuple(frame.patch(rect) for rect in pot.inner)
                scores[ref] = self._score(patches)
                if evidence and scores[ref].percent is not None:
                    allowed.extend(zip(pot.inner, patches, strict=True))
        return Observation(scores, self._masked(allowed) if allowed else None)

    def unknown(self, reason: str) -> Observation:
        return Observation(dict.fromkeys(self.pots, Score(reason=reason)))

    def _masked(self, allowed: list[tuple[Rect, bytes]]) -> RGBFrame:
        crop = self.crop
        pixels = bytearray(3 * crop.w * crop.h)
        for rect, data in allowed:
            row_bytes = 3 * rect.w
            for row in range(rect.h):
                start = 3 * ((rect.y - crop.y + row) * crop.w + rect.x - crop.x)
                pixels[start : start + row_bytes] = data[row * row_bytes : (row + 1) * row_bytes]
        return RGBFrame(crop.w, crop.h, bytes(pixels))


class Canopy(Node):
    def __init__(
        self,
        config: Config,
        profile: Profile,
        source: RGBSource | None,
        calibration_bytes: bytes,
        *,
        clock: Callable[[], int] | None = None,
    ):
        obj = decode(calibration_bytes)
        ttl = obj["ttl_s"]
        if type(ttl) is not int or not 0 <= ttl <= 60:
            raise ValueError("canopy evidence lifetime must be between 0 and 60 seconds")
        fw = digest(Path(__file__).read_bytes())
        cal = "cal:" + digest(calibration_bytes)
        props: Obj = {
            ref: {
                "type": "number",
                "readOnly": True,
                "unit": "%",
                "minimum": 0,
                "maximum": 100,
                "nm:type": "measure",
                "nm:kind": "computed",
                "nm:fresh": {"period_s": 900, "max_age_s": 900},
            }
            for ref in profile.pots
        }
        if ttl:
            props["canopy_frame"] = {
                "type": "object",
                "readOnly": True,
                "nm:type": "capture",
                "nm:capture": {
                    "media": MEDIA,
                    "max_bytes": 3 * profile.crop.w * profile.crop.h + 64,
                    "ttl_s": ttl,
                    "masked": True,
                },
            }
        site = {
            "camera": {
                "purpose": obj["purpose"],
                "mask": "registered pot interiors",
                "retention_s": ttl,
                "indicator": obj["indicator"],
            },
            "cal": cal,
        }
        install = read_only(
            config,
            {
                "title": "Bookcase canopy",
                "version": {"model": "bookcase-canopy@0.1.0"},
                "properties": props,
            },
            fw,
            dict.fromkeys(props, site),
        )
        install.simulated = config.values["mode"] == "replay"
        super().__init__(install, clock=clock)
        self.ttl: int = ttl
        self.cal = cal
        self.profile = profile
        self.source = source

    def _read_frame(self) -> RGBFrame | None:
        if self.source is None:
            return None
        try:
            return self.source.read()
        except (OSError, EOFError, ValueError):
            return None

    def observe(self, *, evidence: bool = False) -> Observation:
        frame = self._read_frame()
        if frame is None:
            return self.profile.unknown("source_unavailable")
        return self.profile.observe(frame, evidence=evidence and self.ttl > 0)

    def samples(self, refs: list[str]) -> Obj:
        observation = self.observe(evidence="canopy_frame" in refs)
        out: Obj = {"pack": []}
        for ref in refs:
            score = observation.scores.get(ref)
            if score is not None and score.percent is not None:
                out["pack"].append({"n": ref, "v": score.percent})
            elif ref == "canopy_frame" and observation.evidence is not None:
                blob = self.handles.put(observation.evidence.ppm(), MEDIA, self.ttl * 1000)
                out["captures"] = [{"n": ref, **blob, "frame": self.clock() & MASK}]
            else:
                why = "blind" if score and score.reason != "source_unavailable" else "no_response"
                out.setdefault("unknown", []).append({"n": ref, "why": why})
        return out

    def score_record(self, *, review_path: Path | None = None) -> Obj:
        frame = self._read_frame()
        observed = datetime.now(UTC)
        sample = (
            self.profile.unknown("source_unavailable")
            if frame is None
            else self.profile.observe(frame)
        )
        record: Obj = {
            "observed": observed.isoformat(),
            "simulated": self.install.simulated,
            "thing": self.install.config.thing,
            "fw": self.install.site["fw"],
            "cal": self.cal,
            "scores": {
                ref: {"cover_pct": score.percent, "reason": score.reason}
                for ref, score in sample.scores.items()
            },
        }
        if review_path is not None:
            record["review"] = self._write_review(frame, review_path)
        return record

    def _write_review(self, frame: RGBFrame | None, path: Path) -> Obj:
        if frame is None:
            return {"digest": None, "reason": "source_unavailable"}
        review = self.profile.review_frame(frame)
        if review is None:
            return {"digest": None, "reason": "unverified_geometry"}
        data = review.ppm()
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        return {"digest": digest(data), "reason": None}


def load_canopy(path: Path) -> Canopy:
    config = Config.load(
        path, {"mode": "string", "source": "string", "calibration": "string"}, output=False
    )
    calibration_bytes = (path.parent / config.values["calibration"]).read_bytes()
    profile = Profile.parse(decode(calibration_bytes))
    source_name: str = config.values["source"]
    source: RGBSource | None
    if not source_name:
        raise ValueError("canopy source is required")
    if config.values["mode"] == "replay":
        source = Replay(path.parent / source_name)
    elif config.values["mode"] == "live":
        try:
            source = Webcam(source_name, profile.size)
        except ImportError:
            source = None
    else:
        raise ValueError("canopy mode must be live or replay")
    return Canopy(config, profile, source, calibration_bytes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--score", action="store_true", help="print one local score as JSON")
    parser.add_argument("--review-ppm", type=Path, help="write a new local masked review image")
    args = parser.parse_args()
    if args.review_ppm is not None and not args.score:
        parser.error("--review-ppm requires --score")
    worker = load_canopy(args.config)
    if args.score:
        try:
            print(encode(worker.score_record(review_path=args.review_ppm)).decode())
        except OSError as exc:
            parser.error(str(exc))
    else:
        serve(worker)


if __name__ == "__main__":
    main()
