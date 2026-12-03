"""Pinned Jetson model runners, imported only for live inference."""

from collections.abc import Sequence
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Any

from neuromast.adapters.config import Obj

from .model import Image, Input, Model


class Vision:
    """RF-DETR detection or SigLIP classification and image embeddings."""

    def __init__(self, model: Model, directory: Path, task: str, labels: tuple[str, ...]):
        self.card = model
        self.directory = directory
        self.task = task
        self.labels = labels
        self.torch: Any = None
        self.pil: Any = None
        self.model: Any = None
        self.processor: Any = None

    def describe(self) -> Obj:
        return self.card.describe()

    def load(self) -> None:
        self.card.verify(self.directory)
        torch = self.torch = import_module("torch")
        tf = import_module("transformers")
        self.pil = import_module("PIL.Image")
        actual = f"{version('transformers')} / {torch.__version__}"
        if actual != self.describe()["runtime"]["version"]:
            raise ValueError(f"unexpected vision runtime {actual}")
        torch.set_num_threads(4)
        if self.task == "detect":
            factory, processor = tf.RfDetrForObjectDetection, tf.AutoImageProcessor
        else:
            factory, processor = tf.SiglipModel, tf.SiglipProcessor
        self.model = (
            factory.from_pretrained(
                self.directory, local_files_only=True, dtype=torch.float16, trust_remote_code=False
            )
            .eval()
            .to("cuda:0")
        )
        if next(self.model.parameters()).device.type != "cuda":
            raise ValueError("vision model did not load on CUDA")
        options = {} if self.task == "detect" else {"use_fast": False}
        self.processor = processor.from_pretrained(self.directory, local_files_only=True, **options)
        torch.cuda.synchronize()

    def infer(self, request: Input) -> Obj:
        frame = request.data
        if not isinstance(frame, Image):
            raise ValueError("vision model requires a prepared RGB image")
        image = self.pil.frombytes("RGB", (frame.width, frame.height), frame.pixels)
        with self.torch.inference_mode():
            result = self.detect(image) if self.task == "detect" else self.classify(image)
        self.torch.cuda.synchronize()
        return result

    def detect(self, image: Any) -> Obj:
        batch = self.processor(images=image, return_tensors="pt")
        batch = batch.to("cuda:0", dtype=self.torch.float16)
        out = self.processor.post_process_object_detection(
            self.model(**batch), threshold=0.5, target_sizes=[(image.height, image.width)]
        )[0]
        labels = out["labels"].cpu().tolist()
        scores = out["scores"].cpu().tolist()
        return {
            "detections": [
                {"label": self.model.config.id2label[label], "score": round(score, 4)}
                for label, score in zip(labels, scores, strict=True)
                if self.model.config.id2label[label] in self.labels
            ]
        }

    def classify(self, image: Any) -> Obj:
        prompts = [f"a photo of an {label}" for label in self.labels]
        batch = self.processor(
            text=prompts, images=image, padding="max_length", return_tensors="pt"
        )
        batch = {
            key: value.to("cuda:0", dtype=self.torch.float16)
            if value.is_floating_point()
            else value.to("cuda:0")
            for key, value in batch.items()
        }
        out = self.model(**batch)
        scores = out.logits_per_image[0].float().softmax(dim=-1).cpu().tolist()
        embedding = out.image_embeds[0].float().cpu().tolist()
        return {
            "scores": [
                {"label": label, "score": round(score, 4)}
                for label, score in zip(self.labels, scores, strict=True)
            ],
            "embedding": embedding,
        }


class MiniLM:
    """CPU ONNX search with an in-memory index and normalized mean pooling."""

    def __init__(self, model: Model, directory: Path, records: Sequence[Obj]):
        self.card = model
        self.directory = directory
        self.records = records
        self.np: Any = None
        self.tokenizer: Any = None
        self.session: Any = None
        self.index: Any = None

    def describe(self) -> Obj:
        return self.card.describe()

    def load(self) -> None:
        weights = self.card.verify(self.directory)
        self.np = import_module("numpy")
        ort = import_module("onnxruntime")
        tokenizers = import_module("tokenizers")
        actual = f"{ort.__version__} / {tokenizers.__version__}"
        if actual != self.describe()["runtime"]["version"]:
            raise ValueError(f"unexpected search runtime {actual}")
        self.tokenizer = tokenizers.Tokenizer.from_file(str(self.directory / "tokenizer.json"))
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        self.tokenizer.enable_truncation(max_length=self.card.manifest["input"]["max_tokens"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(weights), sess_options=options, providers=["CPUExecutionProvider"]
        )
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise ValueError("unexpected search execution provider")
        self.index = self.embed([record["text"] for record in self.records])

    def embed(self, texts: list[str]) -> Any:
        encoded = self.tokenizer.encode_batch(texts)
        inputs = {
            name: self.np.array([getattr(row, field) for row in encoded], dtype=self.np.int64)
            for name, field in (
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
        }
        names = {spec.name for spec in self.session.get_inputs()}
        hidden = self.session.run(
            ["last_hidden_state"], {name: value for name, value in inputs.items() if name in names}
        )[0]
        mask = inputs["attention_mask"][..., None]
        pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1)
        return pooled / self.np.linalg.norm(pooled, axis=1, keepdims=True)

    def infer(self, request: Input) -> Obj:
        if not isinstance(request.data, str):
            raise ValueError("search requires a text query")
        scores = (self.index @ self.embed([request.data])[0]).tolist()
        return {
            "scores": [
                {"id": record["id"], "score": round(score, 5)}
                for record, score in zip(self.records, scores, strict=True)
            ]
        }
