"""A model card names files inside its model directory only, so verify checks what is loaded."""

import hashlib
from pathlib import Path

import pytest

from neuromast.adapters.config import Obj, decode, encode
from neuromast.workers.edge.model import Model

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "jetson" / "detect-objects"
WEIGHTS = b"scripted weights"


def card(tmp: Path, **changes: object) -> Path:
    data: Obj = decode((SAMPLE / "model.json").read_bytes())
    data |= {"digest": "sha256:" + hashlib.sha256(WEIGHTS).hexdigest()} | changes
    path = tmp / "model.json"
    path.write_bytes(encode(data))
    return path


@pytest.mark.parametrize(
    "changes",
    [
        {"weights": "../elsewhere.bin"},
        {"weights": "onnx/../../elsewhere.bin"},
        {"weights": "/tmp/elsewhere.bin"},
        {"weights": ""},
        {"weights": 7},
        {"files": ["config.json", "../elsewhere.bin"]},
        {"files": ["/etc/hosts"]},
    ],
)
def test_file_name_outside_the_model_directory_is_refused(tmp_path: Path, changes: Obj) -> None:
    (tmp_path / "elsewhere.bin").write_bytes(WEIGHTS)
    with pytest.raises(ValueError, match="model directory"):
        Model.read(card(tmp_path, **changes))


def test_weights_symlink_out_of_the_model_directory_is_refused(tmp_path: Path) -> None:
    directory = tmp_path / "model"
    directory.mkdir()
    (tmp_path / "elsewhere.bin").write_bytes(WEIGHTS)
    (directory / "model.safetensors").symlink_to(tmp_path / "elsewhere.bin")
    model = Model.read(card(tmp_path))
    with pytest.raises(ValueError, match="model directory"):
        model.verify(directory)


def test_weights_in_a_subfolder_verify(tmp_path: Path) -> None:
    directory = tmp_path / "model"
    (directory / "onnx").mkdir(parents=True)
    (directory / "onnx" / "model.onnx").write_bytes(WEIGHTS)
    model = Model.read(card(tmp_path, weights="onnx/model.onnx", files=["onnx/model.onnx"]))
    assert model.verify(directory) == directory / "onnx" / "model.onnx"
