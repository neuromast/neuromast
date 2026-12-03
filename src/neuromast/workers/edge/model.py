"""The model interface and pinned metadata shared by live and recorded inference."""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol

from neuromast.adapters.config import Obj, decode
from neuromast.workers.camera import Rect


@dataclass(frozen=True)
class Image:
    """Interleaved RGB, in memory only."""

    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        if min(self.width, self.height) <= 0 or len(self.pixels) != self.width * self.height * 3:
            raise ValueError("invalid RGB image")

    def slice(self, rect: Rect) -> "Image":
        if not rect.fits(self.width, self.height):
            raise ValueError("region outside image")
        stride = self.width * 3
        first = (rect.y * self.width + rect.x) * 3
        last = first + rect.h * stride
        rows = (self.pixels[start : start + rect.w * 3] for start in range(first, last, stride))
        return Image(rect.w, rect.h, b"".join(rows))


def inside(name: object) -> bool:
    """A relative file name with no `..` part, so it cannot leave the model directory."""
    if not isinstance(name, str) or not name.strip():
        return False
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts


@dataclass(frozen=True)
class Model:
    manifest: Obj

    @classmethod
    def read(cls, path: Path) -> "Model":
        data = decode(path.read_bytes())
        if (
            any(
                not isinstance(data.get(key), str) or not data[key].strip()
                for key in ("id", "source", "digest", "licence")
            )
            or not data["source"].startswith("https://")
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["digest"])
            or data.get("provenance") not in ("provenanced", "unprovenanced")
            or not isinstance(data.get("runtime"), dict)
            or any(
                not isinstance(data["runtime"].get(key), str) or not data["runtime"][key].strip()
                for key in ("name", "version", "device", "precision")
            )
        ):
            raise ValueError("invalid model provenance")
        names = [data["weights"]] if "weights" in data else []
        files = data.get("files", [])
        names += files if isinstance(files, list) else [files]
        if not all(inside(name) for name in names):
            raise ValueError("model file names must stay inside the model directory")
        return cls(data)

    def describe(self) -> Obj:
        return {
            key: self.manifest[key]
            for key in ("id", "digest", "licence", "runtime", "provenance", "source")
        }

    def verify(self, directory: Path) -> Path:
        path = directory / self.manifest["weights"]
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("model weights must stay inside the model directory")
        with path.open("rb") as stream:
            actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != self.manifest["digest"]:
            raise ValueError("model weights do not match the declared digest")
        return path


@dataclass(frozen=True)
class Input:
    slot: str
    data: Image | str | None = None


class Backend(Protocol):
    def load(self) -> None: ...
    def infer(self, request: Input) -> Obj: ...
    def describe(self) -> Obj: ...


class Recorded:
    """Replay raw outputs matched to the worker's configured input slots."""

    def __init__(self, model: Model, fixture: Path, inputs: Mapping[str, str] | None):
        self.model = model
        self.fixture = fixture
        self.inputs = inputs
        self.outputs: dict[str, Obj] = {}

    def load(self) -> None:
        obj = decode(self.fixture.read_bytes())
        if (
            obj.get("label") != "scripted"
            or obj.get("model") != self.describe()
            or obj.get("inputs") != self.inputs
            or not isinstance(obj.get("outputs"), dict)
        ):
            raise ValueError("replay input or provenance does not match the recording")
        self.outputs = obj["outputs"]

    def infer(self, request: Input) -> Obj:
        return self.outputs[request.slot]

    def describe(self) -> Obj:
        return self.model.describe()
