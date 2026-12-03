"""Publish bounded model results on the existing read-only driver interface."""

import base64
import re
import struct
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from neuromast.adapters.config import Config, Obj, decode, digest, encode, read_only
from neuromast.adapters.stdio import Node
from neuromast.workers.camera import Rect

from .model import Backend, Image, Input, Model, Recorded
from .vision import Frame, Privacy, file_frames, regular_image

RESULT = "edge_result"
QUERY = "when was the soil last dry"
SAFE_DETECTION = frozenset(
    {"cat", "dog", "bottle", "cup", "book", "bowl", "apple", "banana", "potted plant"}
)
POCKET_LABELS = ("empty pocket", "occupied pocket")


class Unavailable(ValueError):
    """The device contract reason when there is no current reading."""


def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


@dataclass(frozen=True)
class Scenario:
    data: Obj
    task: str
    labels: tuple[str, ...]
    privacy: Privacy | None
    regions: dict[str, Rect]
    max_age_ms: int
    reference_distance: float | None = None

    @classmethod
    def read(cls, path: Path) -> "Scenario":
        obj = decode(path.read_bytes())
        task = obj.get("task")
        if task not in ("detect", "shelf", "search", "ocr", "speech", "summary", "camera"):
            raise ValueError("unknown inference task")
        max_age = obj.get("max_age_ms")
        if type(max_age) is not int or max_age <= 0:
            raise ValueError("max_age_ms must be a positive integer")
        if task in ("search", "speech", "summary"):
            if task == "summary":
                from .language import typed_facts

                typed_facts(obj)
            return cls(obj, task, (), None, {}, max_age)
        if task == "camera":
            from .capture import CaptureSettings

            settings = CaptureSettings.read(obj, SAFE_DETECTION)
            return cls(obj, task, settings.labels, settings.privacy, {}, max_age)
        privacy = Privacy.read(obj)
        if task == "ocr":
            regions = {name: Rect.parse(rect) for name, rect in obj["regions"].items()}
            if (
                not regions
                or len(regions) > 12
                or any(not rect.fits(privacy.crop.w, privacy.crop.h) for rect in regions.values())
            ):
                raise ValueError("invalid OCR token regions")
            score(obj.get("min_confidence"))
            if not isinstance(obj.get("image"), str) or obj.get("static_image") is not True:
                raise ValueError("OCR requires a generated static card")
            return cls(obj, task, (), privacy, regions, max_age)
        labels: tuple[str, ...] = tuple(obj.get("labels", ()))
        if (
            not labels
            or len(set(labels)) != len(labels)
            or not set(labels) <= (SAFE_DETECTION if task == "detect" else set(POCKET_LABELS))
            or (task == "shelf" and set(labels) != set(POCKET_LABELS))
        ):
            raise ValueError("invalid image label allow-list")
        if not isinstance(obj.get("image"), str) or type(obj.get("static_image")) is not bool:
            raise ValueError("configure a regular file and its image freshness policy")
        regions = {"crop": Rect(0, 0, privacy.crop.w, privacy.crop.h)}
        distance = None
        if task == "shelf":
            regions = {name: Rect.parse(rect) for name, rect in obj["regions"].items()}
            if (
                list(regions) != ["left", "right"]
                or any(
                    rect.w < 5 or rect.h < 3 or not rect.fits(privacy.crop.w, privacy.crop.h)
                    for rect in regions.values()
                )
                or (obj["static_image"] and not privacy.crop.x * privacy.crop.y)
            ):
                raise ValueError("invalid fixed shelf regions")
            if "reference_distance" in obj:
                distance = score(obj["reference_distance"])
                if not obj["static_image"] or distance == 0:
                    raise ValueError("reference comparison needs a scripted tray and threshold")
        return cls(obj, task, labels, privacy, regions, max_age, distance)


@dataclass(frozen=True)
class Search:
    query: str
    records: tuple[Obj, ...]

    @classmethod
    def read(cls, path: Path, query: str) -> "Search":
        records = decode(path.read_bytes()).get("records")
        if not isinstance(records, list) or not query.strip() or len(query) > 512:
            raise ValueError("search needs a bounded query and corpus")
        rows = cast(list[object], records)
        if not 1 <= len(rows) <= 64:
            raise ValueError("search needs a bounded query and corpus")
        out: list[Obj] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("invalid search record")
            record = cast(Obj, row)
            ident, kind, text = (record.get(key) for key in ("id", "kind", "text"))
            if (
                not isinstance(ident, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:/#-]{1,128}", ident)
                or ident in seen
                or kind not in ("fact", "note")
                or not isinstance(text, str)
                or not 0 < len(text) <= 600
            ):
                raise ValueError("invalid search record")
            seen.add(ident)
            out.append({"id": ident, "kind": kind, "text": text})
        return cls(query, tuple(out))


def score(value: Any, minimum: float = 0) -> float:
    # The range check refuses NaN and infinities, and compares a long integer without float().
    if type(value) not in (int, float) or not minimum <= value <= 1:
        raise ValueError("invalid model score")
    return float(value)


class EdgeWorker(Node):
    def __init__(
        self,
        config: Config,
        scenario: Scenario,
        backend: Backend,
        *,
        frames: Callable[[], Frame] | None = None,
        search: Search | None = None,
        baseline: Callable[[Image], Obj] | None = None,
        reference: Image | None = None,
        clock: Callable[[], int] = monotonic_ms,
    ):
        self.scenario = scenario
        self.backend = backend
        self.frames = frames
        self.search = search
        self.baseline = baseline
        self.reference = reference
        self.reference_embeddings: dict[str, list[float]] = {}
        self.replay = isinstance(backend, Recorded)
        self.provenance = backend.describe()
        self.observation_clock = clock
        self.input_digests = {"scenario": digest(encode(scenario.data))}
        if search is not None:
            self.input_digests |= {
                "query": digest(encode(search.query)),
                "corpus": digest(encode(search.records)),
            }
        privacy = scenario.privacy
        site: Obj = {"world_text": True}
        if privacy is not None:
            site["camera"] = {
                "purpose": privacy.purpose,
                "mask": encode(scenario.data["mask"]).decode(),
                "retention_s": privacy.retention_s,
                "indicator": True,
            }
        code = Path(__file__).parent
        files = [*sorted(code.glob("*.py")), code.parent / "camera.py"]
        fw = digest(b"".join(file.read_bytes() for file in files))
        self.pipeline_digest = digest(encode([fw, self.input_digests, self.provenance]))
        install = read_only(
            config,
            {
                "title": scenario.data["title"],
                "version": {"model": "edge-inference@0.1.0"},
                "properties": {
                    RESULT: {
                        "type": "string",
                        "readOnly": True,
                        "nm:type": "state",
                        "nm:kind": "inferred",
                        "nm:fresh": {
                            "period_s": 1,
                            "max_age_s": scenario.max_age_ms / 1000,
                        },
                        "model_provenance": self.provenance,
                        "pipeline_digest": self.pipeline_digest,
                    }
                },
            },
            fw,
            {RESULT: site},
        )
        super().__init__(install)

    def load(self) -> None:
        self.backend.load()
        if self.scenario.reference_distance is None:
            return
        privacy = self.scenario.privacy
        if not self.replay and (self.reference is None or privacy is None):
            raise ValueError("missing shelf reference")
        masked = privacy.apply(self.reference) if privacy and self.reference else None
        self.reference_embeddings = {
            name: self.embedding(
                self.backend.infer(
                    Input("reference:" + name, masked.slice(rect) if masked else None)
                )
            )
            for name, rect in self.scenario.regions.items()
        }

    def fresh(self, captured_ms: int) -> None:
        if not 0 <= self.observation_clock() - captured_ms <= self.scenario.max_age_ms:
            raise Unavailable("no_response")

    def image_outputs(self) -> tuple[dict[str, Obj], Obj | None]:
        scenario = self.scenario
        if self.replay:
            outputs = {name: self.backend.infer(Input(name)) for name in scenario.regions}
            baseline = (
                self.backend.infer(Input("pixel_baseline"))
                if scenario.task == "shelf" and scenario.data["static_image"]
                else None
            )
            return outputs, baseline
        if self.frames is None or scenario.privacy is None:
            raise Unavailable("no_response")
        raw = self.frames()
        self.fresh(raw.captured_ms)
        frame = scenario.privacy.apply(raw.image)
        outputs: dict[str, Obj] = {}
        for name, rect in scenario.regions.items():
            if scenario.privacy.covered(frame, rect):
                raise Unavailable("blind")
            outputs[name] = self.backend.infer(Input(name, frame.slice(rect)))
            self.fresh(raw.captured_ms)
        baseline = self.baseline(raw.image) if self.baseline else None
        self.fresh(raw.captured_ms)
        return outputs, baseline

    def detector(self, result: Obj) -> tuple[Obj, Obj]:
        counts: dict[str, list[float]] = defaultdict(list)
        kept: list[Obj] = []
        for item in result["detections"]:
            label = item["label"]
            if label in self.scenario.labels:
                confidence = score(item["score"])
                counts[label].append(confidence)
                kept.append({"label": label, "score": confidence})
        return {
            "counts": {
                label: {
                    "count": len(counts[label]),
                    "confidence": max(counts[label], default=None),
                }
                for label in self.scenario.labels
            }
        }, {"detections": kept}

    def shelf(self, outputs: dict[str, Obj], baseline: Obj | None) -> tuple[Obj, Obj]:
        from .shelf import cosine_distance

        regions: Obj = {}
        clean: Obj = {}
        for name, result in outputs.items():
            scores = {
                item["label"]: score(item["score"])
                for item in result["scores"]
                if item["label"] in self.scenario.labels
            }
            if set(scores) != set(self.scenario.labels):
                raise ValueError("missing shelf classifier score")
            embedding = self.embedding(result)
            top = max(scores, key=scores.__getitem__)
            packed = struct.pack(f"<{len(embedding)}e", *embedding)
            regions[name] = {
                "label": top,
                "confidence": scores[top],
                "embedding": {
                    "dimensions": len(embedding),
                    "format": "base64-float16-le",
                    "data": base64.b64encode(packed).decode("ascii"),
                },
            }
            clean[name] = {
                "scores": [{"label": key, "score": value} for key, value in scores.items()],
                "embedding": embedding,
            }
            if self.scenario.reference_distance is not None:
                reference = self.reference_embeddings[name]
                distance = cosine_distance(embedding, reference)
                threshold = self.scenario.reference_distance
                regions[name]["reference"] = {
                    "distance": round(distance, 6),
                    "threshold": threshold,
                    "label": "occupied" if distance >= threshold else "empty",
                }
                clean["reference:" + name] = {"embedding": reference}
        if baseline is None:
            return {"regions": regions}, clean
        clean["pixel_baseline"] = baseline
        return {"regions": regions, "pixel_baseline": baseline}, clean

    @staticmethod
    def embedding(result: Obj) -> list[float]:
        embedding = [score(value, -1) for value in result["embedding"]]
        if len(embedding) != 768:
            raise ValueError("unexpected shelf embedding size")
        return embedding

    def read_tokens(self, outputs: dict[str, Obj]) -> tuple[Obj, Obj]:
        tokens: Obj = {}
        clean: Obj = {}
        for name, result in outputs.items():
            text, confidence = result["text"], result["confidence"]
            confidence = score(confidence) if confidence is not None else None
            if not isinstance(text, str) or len(text) > 48:
                raise ValueError("invalid OCR token")
            read = bool(
                re.fullmatch(r"[A-Za-z0-9-]+", text)
                and confidence is not None
                and confidence >= self.scenario.data["min_confidence"]
            )
            tokens[name] = {
                "status": "read" if read else "unread",
                "text": text if read else None,
                "confidence": confidence,
            }
            clean[name] = {"text": text if read else "", "confidence": confidence}
        return {"tokens": tokens}, clean

    def evaluate(self) -> tuple[Obj, Obj]:
        """Return the fact payload and safe model outputs suitable for recording."""
        if self.search is not None:
            raw = self.backend.infer(Input("query", self.search.query))
            scores = {item["id"]: score(item["score"], -1) for item in raw["scores"]}
            if scores.keys() != {record["id"] for record in self.search.records}:
                raise ValueError("search scores do not match indexed records")
            ranked = sorted(
                (record | {"score": scores[record["id"]]} for record in self.search.records),
                key=lambda record: (-record["score"], record["id"]),
            )
            summary, outputs = {"matches": ranked[:3]}, {"query": raw}
        elif self.scenario.task == "camera":
            summary, outputs = self.backend.infer(Input("camera")), {}
        elif self.scenario.task in ("speech", "summary"):
            from .language import speech_fact, summary_fact

            task = self.scenario.task
            raw = self.backend.infer(Input(task))
            summary = (
                speech_fact(raw) if task == "speech" else summary_fact(raw, self.scenario.data)
            )
            outputs = {task: raw}
        else:
            outputs, baseline = self.image_outputs()
            if self.scenario.task == "detect":
                summary, clean = self.detector(outputs["crop"])
                outputs = {"crop": clean}
            elif self.scenario.task == "ocr":
                summary, outputs = self.read_tokens(outputs)
            else:
                summary, outputs = self.shelf(outputs, baseline)
        return {"model": self.provenance, **summary}, outputs

    def samples(self, refs: list[str]) -> Obj:
        out = super().samples([ref for ref in refs if ref != RESULT])
        if RESULT not in refs:
            return out
        try:
            payload, _ = self.evaluate()
            value = encode(payload)
            if len(encode(value.decode())) > self.peer_rx - 512:
                raise ValueError("edge reading exceeds the result budget")
        except Unavailable as exc:
            out["unknown"].append({"n": RESULT, "why": str(exc)})
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            out["unknown"].append({"n": RESULT, "why": "fault"})
        else:
            out["pack"].append({"n": RESULT, "vs": value.decode()})
            if not out["unknown"]:
                del out["unknown"]
        return out


def build_worker(
    path: Path,
    *,
    assets: Path | None = None,
    corpus: Path | None = None,
    query: str | None = None,
) -> EdgeWorker:
    config = Config.load(path, {"scenario": "string", "model": "string"}, output=False)
    root = path.parent
    scenario = Scenario.read(root / config.values["scenario"])
    model = Model.read(root / config.values["model"])
    search = None
    if scenario.task == "search":
        if corpus is None:
            raise ValueError("local search requires a gateway corpus")
        search = Search.read(corpus, QUERY if query is None else query)
    inputs = {"scenario": digest(encode(scenario.data))}
    if search is not None:
        inputs |= {"query": digest(encode(search.query)), "corpus": digest(encode(search.records))}
    frames, baseline, reference = None, None, None
    backend: Backend
    if scenario.task == "camera":
        from .capture import CaptureSettings, SyntheticCapture

        if assets is not None:
            raise ValueError("live capture is available only through the local timing command")
        settings = CaptureSettings.read(scenario.data, SAFE_DETECTION)
        backend = SyntheticCapture(model, settings)
    elif assets is None:
        backend = Recorded(model, root / "recorded.json", inputs)
    elif search is not None:
        from .live import MiniLM

        backend = MiniLM(model, assets / "model", search.records)
    elif scenario.task in ("speech", "summary"):
        from .language import Language

        backend = Language(model, assets, scenario.data)
    else:
        from .live import Vision
        from .ocr import OCR

        backend = (
            OCR(model)
            if scenario.task == "ocr"
            else Vision(model, assets / "model", scenario.task, scenario.labels)
        )
        path = assets / scenario.data["image"]
        frames = file_frames(path, monotonic_ms, static=scenario.data["static_image"])
        if scenario.task == "shelf" and scenario.data["static_image"]:
            from .shelf import empty_scene, pixel_baseline, scripted_scene

            privacy = scenario.privacy
            assert privacy is not None
            empty = empty_scene(privacy.crop)
            reference = empty

            def shelf_frames() -> Frame:
                actual = scripted_scene(
                    regular_image(path), empty, privacy.crop, scenario.regions["right"]
                )
                return Frame(actual, monotonic_ms())

            def shelf_baseline(actual: Image) -> Obj:
                return pixel_baseline(actual, empty, privacy, scenario.regions)

            frames = shelf_frames
            baseline = shelf_baseline
    return EdgeWorker(
        config,
        scenario,
        backend,
        frames=frames,
        search=search,
        baseline=baseline,
        reference=reference,
    )


def load_worker(
    path: Path,
    *,
    assets: Path | None = None,
    corpus: Path | None = None,
    query: str | None = None,
) -> EdgeWorker:
    worker = build_worker(path, assets=assets, corpus=corpus, query=query)
    worker.load()
    return worker
