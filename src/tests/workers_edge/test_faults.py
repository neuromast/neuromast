"""A model output or capture file the worker cannot use is an unknown `fault`, never a crash."""

import sys
from pathlib import Path
from types import ModuleType

import pytest

from neuromast.adapters.config import Obj, decode
from neuromast.workers.edge.model import Input
from neuromast.workers.edge.vision import MAX_PIXELS, Frame, read_image
from neuromast.workers.edge.worker import RESULT
from tests.workers_edge.test_worker import Probe, raw, worker

FAULT = {"pack": [], "unknown": [{"n": RESULT, "why": "fault"}]}


class Outputs(Probe):
    """Return each scripted raw output in turn, then the usual detections."""

    def __init__(self, *outputs: Obj):
        super().__init__(lambda _: None)
        self.outputs = list(outputs)

    def infer(self, request: Input) -> Obj:
        return self.outputs.pop(0) if self.outputs else super().infer(request)


class Bomb(Exception):
    """Pillow's DecompressionBombError is a plain Exception, not an OSError."""


class Header:
    """An opened image whose header claims a size; decoding it must not start."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height

    def __enter__(self) -> "Header":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def convert(self, mode: str) -> object:
        pytest.fail("an oversized image was decoded")


def fake_pillow(monkeypatch: pytest.MonkeyPatch, opened: object) -> None:
    def open_image(_: object) -> object:
        if isinstance(opened, BaseException):
            raise opened
        return opened

    package, image = ModuleType("PIL"), ModuleType("PIL.Image")
    image.__dict__.update(open=open_image, DecompressionBombError=Bomb)
    package.__dict__["Image"] = image
    monkeypatch.setitem(sys.modules, "PIL", package)
    monkeypatch.setitem(sys.modules, "PIL.Image", image)


def long_integer(sign: bytes = b"") -> object:
    # What the canonical decoder yields for a 400-digit JSON integer.
    return decode(b'{"s":' + sign + b"1" + b"0" * 400 + b"}")["s"]


@pytest.mark.parametrize(
    "score",
    [long_integer(), long_integer(b"-"), "0.9", float("nan")],
    ids=["long", "negative-long", "string", "nan"],
)
def test_unusable_score_is_a_fault_and_the_next_read_is_served(
    tmp_path: Path, score: object
) -> None:
    probe = Outputs({"detections": [{"label": "cat", "score": score}]})
    node = worker(tmp_path, lambda: Frame(raw(), 20), probe)
    assert node.samples([RESULT]) == FAULT
    assert [item["n"] for item in node.samples([RESULT])["pack"]] == [RESULT]


@pytest.mark.parametrize(
    "opened",
    [Bomb("decompression bomb"), Header(MAX_PIXELS + 1, 1), ModuleNotFoundError("no Pillow")],
    ids=["bomb", "over-bound", "no-pillow"],
)
def test_unreadable_capture_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: object
) -> None:
    if isinstance(opened, ModuleNotFoundError):
        monkeypatch.setitem(sys.modules, "PIL", None)
    else:
        fake_pillow(monkeypatch, opened)
    capture = tmp_path / "feed.png"
    capture.write_bytes(b"scripted capture")
    with pytest.raises(ValueError):
        read_image(capture)


def test_oversized_capture_is_a_fault_and_the_next_read_is_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_pillow(monkeypatch, Bomb("decompression bomb"))
    capture = tmp_path / "feed.png"
    capture.write_bytes(b"scripted capture")
    reads = 0

    def frames() -> Frame:
        nonlocal reads
        reads += 1
        return Frame(read_image(capture)[0], 20) if reads == 1 else Frame(raw(), 20)

    node = worker(tmp_path, frames, Probe(lambda _: None))
    assert node.samples([RESULT]) == FAULT
    assert [item["n"] for item in node.samples([RESULT])["pack"]] == [RESULT]
