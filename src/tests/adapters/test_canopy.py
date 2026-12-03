"""Scripted RGB geometry, visibility, wire and source-loss checks."""

import base64
import runpy
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from neuromast.adapters.config import decode, digest, encode, validator
from neuromast.adapters.stdio import Refusal
from neuromast.workers.camera import Rect
from neuromast.workers.canopy import RGB, Profile, RGBFrame, load_canopy

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plant-bookcase"


@pytest.fixture
def replay(tmp_path: Path) -> Path:
    runpy.run_path(str(EXAMPLES / "canopy_replay.py"))["make_replay"](tmp_path / "sample")
    return tmp_path / "sample"


def raw_frame(replay: Path) -> RGBFrame:
    return RGBFrame.load(replay / "replay" / "0001.ppm")


def paint(frame: RGBFrame, rect: Rect, pixel: RGB) -> RGBFrame:
    data = bytearray(frame.pixels)
    for y in range(rect.y, rect.y + rect.h):
        start = 3 * (y * frame.width + rect.x)
        data[start : start + 3 * rect.w] = bytes(pixel) * rect.w
    return RGBFrame(frame.width, frame.height, bytes(data))


def assert_cover(sample: dict[str, object]) -> None:
    assert sample["pack"] == [
        {"n": "canopy_a", "v": 30.0},
        {"n": "canopy_b", "v": 50.0},
        {"n": "canopy_c", "v": 0.0},
        {"n": "canopy_d", "v": 100.0},
    ]


def test_scripted_scores_and_explicit_replay_end(replay: Path) -> None:
    worker = load_canopy(replay / "config.json")
    refs = list(worker.profile.pots)
    sample = worker.read({"refs": refs})
    assert_cover(sample)
    assert validator("methods", "#/$defs/samples").is_valid(sample)
    assert worker.install.simulated
    assert not worker.install.actions
    assert set(worker.install.installed["properties"]) == set(refs)
    assert not worker.handles.blobs
    lost = worker.read({"refs": refs})
    assert lost["pack"] == []
    assert lost["unknown"] == [{"n": ref, "why": "no_response"} for ref in refs]


@pytest.mark.parametrize(
    ("fixture", "reason", "all_pots"),
    [
        ("dark", "dark", True),
        ("shifted", "registration_changed", True),
        ("size", "frame_size_changed", True),
        ("lighting", "lighting_changed", True),
        ("missing", "pot_missing_or_moved", False),
        ("rim", "rim_obscured", False),
        ("interior", "interior_obscured", False),
    ],
)
def test_invalid_frames(replay: Path, fixture: str, reason: str, all_pots: bool) -> None:
    worker = load_canopy(replay / "config.json")
    profile = worker.profile
    frame = raw_frame(replay)
    first = profile.pots["canopy_a"]
    if fixture == "dark":
        frame = RGBFrame(frame.width, frame.height, bytes(len(frame.pixels)))
    elif fixture == "shifted":
        frame = RGBFrame(frame.width, frame.height, b"\x00" * 3 + frame.pixels[:-3])
    elif fixture == "size":
        frame = RGBFrame(1, 1, bytes(3))
    elif fixture == "lighting":
        frame = paint(frame, profile.neutral.rect, (230, 215, 190))
    elif fixture == "missing":
        frame = paint(frame, first.marks[0].rect, (0, 0, 0))
        frame = paint(frame, first.inner[0], (0, 0, 0))
    elif fixture == "rim":
        frame = paint(frame, first.rim[0].rect, (230, 150, 130))
    else:
        # The entire rim, pot tag and registration stay visible.
        frame = paint(frame, Rect(first.inner[0].x + 1, first.inner[0].y, 1, 2), (230, 150, 130))

    observation = profile.observe(frame, evidence=True)
    affected = list(profile.pots) if all_pots else ["canopy_a"]
    for ref in affected:
        assert observation.scores[ref].percent is None
        assert observation.scores[ref].reason == reason
    if all_pots:
        assert observation.evidence is None
    else:
        assert observation.scores["canopy_b"].percent == 50.0
        assert observation.evidence is not None

    (replay / "replay" / "0001.ppm").write_bytes(frame.ppm())
    sample = worker.read({"refs": list(profile.pots)})
    assert sample["unknown"] == [{"n": ref, "why": "blind"} for ref in affected]
    assert validator("methods", "#/$defs/samples").is_valid(sample)


def test_capture_releases_only_valid_interiors_and_expires(replay: Path) -> None:
    cal_file = replay / "calibration.json"
    calibration = decode(cal_file.read_bytes())
    calibration["ttl_s"] = 2
    cal_file.write_bytes(encode(calibration))
    worker = load_canopy(replay / "config.json")
    profile = worker.profile
    raw = raw_frame(replay)
    raw = paint(raw, profile.pots["canopy_c"].rim[0].rect, (199, 170, 140))
    (replay / "replay" / "0001.ppm").write_bytes(raw.ppm())
    now = [20]
    worker.clock = worker.handles.clock = lambda: now[0]
    worker.peer_rx = 1000

    sample = worker.read({"refs": ["canopy_c", "canopy_frame"]})
    (capture,) = sample["captures"]
    assert sample["unknown"] == [{"n": "canopy_c", "why": "blind"}]
    assert validator("methods", "#/$defs/samples").is_valid(sample)
    assert "b64" not in capture and capture["expires"] == 2020
    data = bytearray()
    for i in range(2):
        part = worker.read({"handle": capture["handle"], "part": i})
        data.extend(base64.b64decode(part["b64"], validate=True))
    assert capture["digest"] == digest(bytes(data))
    evidence_path = replay / "evidence.ppm"
    evidence_path.write_bytes(data)
    evidence = RGBFrame.load(evidence_path)
    crop = profile.crop
    allowed_pixels = {
        (x, y)
        for ref, pot in profile.pots.items()
        if ref != "canopy_c"
        for rect in pot.inner
        for x in range(rect.x, rect.x + rect.w)
        for y in range(rect.y, rect.y + rect.h)
    }
    for y in range(crop.h):
        for x in range(crop.w):
            source = Rect(x + crop.x, y + crop.y, 1, 1)
            expected = raw.patch(source) if (source.x, source.y) in allowed_pixels else bytes(3)
            assert evidence.patch(Rect(x, y, 1, 1)) == expected
    now[0] = 2020
    with pytest.raises(Refusal, match="expired"):
        worker.read({"handle": capture["handle"], "part": 0})


@pytest.mark.parametrize("registered", [True, False])
def test_local_review_uses_the_scored_frame_and_registered_mask(
    replay: Path, registered: bool
) -> None:
    config = replay / "config.json"
    profile = load_canopy(config).profile
    first = profile.pots["canopy_a"]
    obstruction = (230, 150, 130)
    frame = paint(raw_frame(replay), first.inner[0], obstruction)
    # Colour everything outside the registered areas so a leaky mask is visible.
    frame = paint(frame, Rect(0, 0, frame.width, 1), (200, 90, 80))
    frame = paint(frame, Rect(8, 7, 4, 3), (200, 90, 80))
    if not registered:
        frame = paint(frame, profile.registration[0].rect, (0, 0, 0))
    (replay / "replay" / "0001.ppm").write_bytes(frame.ppm())

    review_path = replay / "review.ppm"
    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "neuromast.workers.canopy",
            "--config",
            str(config),
            "--score",
            "--review-ppm",
            str(review_path),
        ),
        capture_output=True,
        check=True,
    )
    record = decode(result.stdout)
    if not registered:
        assert record["scores"]["canopy_a"]["reason"] == "registration_changed"
        assert record["review"] == {"digest": None, "reason": "unverified_geometry"}
        assert not review_path.exists()
        return

    assert record["scores"]["canopy_a"] == {"cover_pct": None, "reason": "interior_obscured"}
    assert record["scores"]["canopy_b"]["cover_pct"] == 50.0
    assert record["review"] == {"digest": digest(review_path.read_bytes()), "reason": None}
    assert review_path.stat().st_mode & 0o777 == 0o600
    review = RGBFrame.load(review_path)
    crop = profile.crop
    assert (review.width, review.height) == (crop.w, crop.h)
    regions = [profile.neutral.rect, *(mark.rect for mark in profile.registration)]
    for pot in profile.pots.values():
        regions.extend((*pot.inner, *(mark.rect for mark in (*pot.marks, *pot.rim))))
    for y in range(crop.h):
        for x in range(crop.w):
            sx, sy = x + crop.x, y + crop.y
            allowed = any(
                rect.x <= sx < rect.x + rect.w and rect.y <= sy < rect.y + rect.h
                for rect in regions
            )
            expected = frame.patch(Rect(sx, sy, 1, 1)) if allowed else bytes(3)
            assert review.patch(Rect(x, y, 1, 1)) == expected


def test_overlapping_regions_refused(replay: Path) -> None:
    obj = decode((replay / "calibration.json").read_bytes())
    obj["pots"]["canopy_b"]["inner"] = obj["pots"]["canopy_a"]["inner"]
    with pytest.raises(ValueError, match="overlapping"):
        Profile.parse(obj)


def test_live_never_uses_recordings_for_missing_cv2(
    replay: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(name: str) -> ModuleType:
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr("neuromast.workers.canopy.import_module", missing)
    config = decode((replay / "config.json").read_bytes())
    config["config"].update(mode="live", source="/dev/video0")
    (replay / "config.json").write_bytes(encode(config))
    worker = load_canopy(replay / "config.json")
    assert not worker.install.simulated
    assert worker.observe().scores["canopy_a"].reason == "source_unavailable"
    assert worker.read({"refs": ["canopy_a"]})["unknown"] == [
        {"n": "canopy_a", "why": "no_response"}
    ]


def test_live_bgr_preserved_as_rgb_and_recovers(
    replay: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = raw_frame(replay)
    bgr = b"".join(raw.pixels[i : i + 3][::-1] for i in range(0, len(raw.pixels), 3))
    released: list[bool] = []
    available = iter((True, False, True))

    class Matrix:
        shape = raw.height, raw.width, 3

        def __init__(self, pixels: bytes):
            self.pixels = pixels

        def tobytes(self) -> bytes:
            return self.pixels

    class Capture:
        def isOpened(self) -> bool:
            return True

        def set(self, _prop: int, _value: int) -> bool:
            return True

        def read(self) -> tuple[bool, Matrix]:
            return next(available), Matrix(bgr)

        def release(self) -> None:
            released.append(True)

    class CV:
        CAP_V4L2 = 200
        CAP_PROP_FRAME_WIDTH = 3
        CAP_PROP_FRAME_HEIGHT = 4
        COLOR_BGR2RGB = 4
        error = RuntimeError

        def VideoCapture(self, device: str, backend: int) -> Capture:
            assert device == "/dev/video0" and backend == self.CAP_V4L2
            return Capture()

        def cvtColor(self, matrix: Matrix, code: int) -> Matrix:
            assert matrix.pixels[:3] == raw.pixels[:3][::-1] and code == self.COLOR_BGR2RGB
            return Matrix(raw.pixels)

    def fake_cv(name: str) -> CV:
        assert name == "cv2"
        return CV()

    monkeypatch.setattr("neuromast.workers.canopy.import_module", fake_cv)
    config = decode((replay / "config.json").read_bytes())
    config["config"].update(mode="live", source="/dev/video0")
    (replay / "config.json").write_bytes(encode(config))
    worker = load_canopy(replay / "config.json")
    assert_cover(worker.read({"refs": list(worker.profile.pots)}))
    assert worker.observe().scores["canopy_a"].reason == "source_unavailable"
    assert_cover(worker.read({"refs": list(worker.profile.pots)}))
    assert released == [True, True, True]


def test_canopy_process_reads_stdin_route(replay: Path) -> None:
    import shlex

    config = replay / "config.json"
    worker = shlex.join((sys.executable, "-m", "neuromast.workers.canopy", "--config", str(config)))
    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "neuromast.cli",
            "doctor",
            "--target",
            f"stdio:{worker}",
            "--read-ref",
            "canopy_a",
            "--read-ref",
            "canopy_d",
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "PASS  route/read  Each of 2 requested refs appears once." in result.stdout
    score = subprocess.run(
        (sys.executable, "-m", "neuromast.workers.canopy", "--config", str(config), "--score"),
        capture_output=True,
        check=True,
    )
    record = decode(score.stdout)
    assert record["simulated"] and record["scores"]["canopy_a"]["cover_pct"] == 30.0
    assert record["cal"] == "cal:" + digest((replay / "calibration.json").read_bytes())
