"""Run the packaged PaddleOCR models locally on bounded token regions."""

import hashlib
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Any

from neuromast.adapters.config import Obj

from .model import Image, Input, Model


class OCR:
    def __init__(self, model: Model):
        self.card = model
        self.engine: Any = None
        self.np: Any = None

    def describe(self) -> Obj:
        return self.card.describe()

    def load(self) -> None:
        self.np = import_module("numpy")
        rapidocr = import_module("rapidocr")
        actual = f"{version('rapidocr')} / {version('onnxruntime')}"
        if actual != self.describe()["runtime"]["version"]:
            raise ValueError(f"unexpected OCR runtime {actual}")
        if rapidocr.__file__ is None:
            raise ValueError("packaged OCR weights are unavailable")
        folder = Path(rapidocr.__file__).parent / "models"
        detect = folder / "PP-OCRv6_det_small.onnx"
        recognise = folder / "PP-OCRv6_rec_small.onnx"
        combined = hashlib.sha256()
        for path in (detect, recognise):
            with path.open("rb") as stream:
                combined.update(hashlib.file_digest(stream, "sha256").digest())
        if "sha256:" + combined.hexdigest() != self.card.manifest["digest"]:
            raise ValueError("OCR weights do not match the declared digest")
        self.engine = rapidocr.RapidOCR(
            params={
                "Global.use_cls": False,
                "Global.log_level": "error",
                "Det.model_path": str(detect),
                "Rec.model_path": str(recognise),
                "Det.limit_side_len": 640,
                "Det.limit_type": "max",
                "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )
        self.engine._load_det_model()
        self.engine._load_rec_model()
        for stage in (self.engine.text_det, self.engine.text_rec):
            if stage.session.session.get_providers() != ["CPUExecutionProvider"]:
                raise ValueError("OCR did not load on the CPU")

    def infer(self, request: Input) -> Obj:
        image = request.data
        if not isinstance(image, Image):
            raise ValueError("OCR requires a prepared RGB image")
        rgb = self.np.frombuffer(image.pixels, dtype=self.np.uint8)
        bgr = rgb.reshape((image.height, image.width, 3))[:, :, ::-1].copy()
        out = self.engine(bgr)
        if out.txts is None or out.scores is None or len(out.txts) != 1 or len(out.scores) != 1:
            return {"text": "", "confidence": None}
        return {"text": out.txts[0].strip(), "confidence": float(out.scores[0])}
