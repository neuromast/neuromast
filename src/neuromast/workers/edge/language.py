"""Bounded transcription of a pinned public clip and summaries of typed facts."""

import hashlib
import os
import re
import stat
import wave
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast

from neuromast.adapters.config import Obj, encode

from .model import Input, Model

SAMPLE_RATE = 16000
MAX_SECONDS = 15


def typed_facts(scenario: Obj) -> list[Obj]:
    raw = scenario.get("facts")
    if not isinstance(raw, list):
        raise ValueError("summary requires a bounded list of typed facts")
    facts = cast(list[object], raw)
    if not 1 <= len(facts) <= 8:
        raise ValueError("summary requires a bounded list of typed facts")
    seen: set[str] = set()
    for row in facts:
        if not isinstance(row, dict):
            raise ValueError("invalid typed fact")
        fact = cast(Obj, row)
        if fact.keys() != {"ref", "kind", "state", "value"}:
            raise ValueError("invalid typed fact")
        ref, value = fact["ref"], fact["value"]
        if (
            not isinstance(ref, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", ref)
            or ref in seen
            or fact["kind"] not in ("measured", "computed", "inferred")
            or fact["state"] not in ("fresh", "stale", "unknown")
            or (
                value is not None
                and (
                    not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9 _-]{0,47}", value)
                )
            )
            or (value is None) != (fact["state"] == "unknown")
        ):
            raise ValueError("invalid typed fact")
        seen.add(ref)
    return cast(list[Obj], facts)


def speech_fact(raw: Obj) -> Obj:
    segments: list[Obj] = raw["segments"]
    previous = 0.0
    if not 1 <= len(segments) <= 20:
        raise ValueError("transcript has no bounded timed segments")
    for segment in segments:
        start, end, text = (segment[key] for key in ("start_s", "end_s", "text"))
        if (
            not isinstance(start, int | float)
            or not isinstance(end, int | float)
            or not previous <= start < end <= MAX_SECONDS
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > 256
        ):
            raise ValueError("invalid transcript segment")
        previous = end
    return {"transcript": " ".join(row["text"] for row in segments), "segments": segments}


def summary_fact(raw: Obj, scenario: Obj) -> Obj:
    text = raw["summary"]
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError("invalid summary")
    sentences = re.findall(r"[^.!?]+[.!?]", text)
    if len(sentences) != 2 or "".join(sentences).strip() != text:
        raise ValueError("summary must have two complete sentences")
    return {"summary": text, "source_facts": typed_facts(scenario), "use": "advisory"}


class Language:
    def __init__(self, model: Model, assets: Path, scenario: Obj):
        self.card = model
        self.assets = assets
        self.scenario = scenario
        self.torch: Any = None
        self.model: Any = None
        self.processor: Any = None
        self.inputs: Any = None

    def describe(self) -> Obj:
        return self.card.describe()

    def load(self) -> None:
        directory = self.assets / "model"
        self.card.verify(directory)
        tf = import_module("transformers")
        torch = self.torch = import_module("torch")
        actual = f"{version('transformers')} / {torch.__version__}"
        if actual != self.describe()["runtime"]["version"]:
            raise ValueError(f"unexpected language runtime {actual}")
        torch.set_num_threads(4)
        speech = self.scenario["task"] == "speech"
        factory = tf.WhisperForConditionalGeneration if speech else tf.AutoModelForCausalLM
        processor = tf.WhisperProcessor if speech else tf.AutoTokenizer
        self.model = (
            factory.from_pretrained(
                directory, local_files_only=True, dtype=torch.float16, trust_remote_code=False
            )
            .eval()
            .to("cuda:0")
        )
        if next(self.model.parameters()).device.type != "cuda":
            raise ValueError("language model did not load on CUDA")
        self.processor = processor.from_pretrained(directory, local_files_only=True)
        self.inputs = self.audio_inputs() if speech else self.summary_inputs()
        torch.cuda.synchronize()

    def audio_inputs(self) -> Any:
        path = self.assets / self.scenario["audio"]
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("voice note source must be a regular WAV")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                raise ValueError("voice note requires a bounded regular WAV")
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != self.scenario["public_input"]["sha256"]:
                raise ValueError("voice note input does not match the public clip")
            stream.seek(0)
            with wave.open(stream) as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (
                    1,
                    2,
                    SAMPLE_RATE,
                ) or not 0 < wav.getnframes() <= SAMPLE_RATE * MAX_SECONDS:
                    raise ValueError("expected a short mono PCM WAV")
                audio = wav.readframes(wav.getnframes())
        np = import_module("numpy")
        waveform = np.frombuffer(audio, "<i2").astype(np.float32) / 32768
        batch = self.processor(
            waveform, sampling_rate=SAMPLE_RATE, return_tensors="pt", return_attention_mask=True
        )
        return self.on_device(batch)

    def summary_inputs(self) -> Any:
        facts = encode(typed_facts(self.scenario)).decode()
        example = (
            '[{"ref":"door","kind":"measured","state":"fresh","value":"closed"},'
            '{"ref":"fan","kind":"measured","state":"fresh","value":"off"}]'
        )
        messages = [
            {
                "role": "system",
                "content": "Summarize the facts in exactly two plain sentences. "
                "Only use the facts provided.",
            },
            {"role": "user", "content": example},
            {"role": "assistant", "content": "The door is closed. The fan is off."},
            {"role": "user", "content": facts},
        ]
        prompt = self.processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        batch = self.processor(prompt, add_special_tokens=False, return_tensors="pt")
        if batch["input_ids"].shape[1] > self.card.manifest["input"]["max_tokens"]:
            raise ValueError("summary prompt exceeds the token budget")
        return self.on_device(batch)

    def on_device(self, batch: Any) -> Any:
        return {
            key: value.to("cuda:0", dtype=self.torch.float16)
            if value.is_floating_point()
            else value.to("cuda:0")
            for key, value in batch.items()
        }

    def infer(self, request: Input) -> Obj:
        with self.torch.inference_mode():
            result = self.transcribe() if request.slot == "speech" else self.summarise()
        self.torch.cuda.synchronize()
        return result

    def transcribe(self) -> Obj:
        ids = self.model.generate(
            **self.inputs, max_new_tokens=64, do_sample=False, return_timestamps=True
        )
        decoded = self.processor.tokenizer.decode(
            ids[0].cpu().tolist(), skip_special_tokens=True, output_offsets=True
        )
        return {
            "segments": [
                {"start_s": round(start, 2), "end_s": round(end, 2), "text": item["text"].strip()}
                for item in decoded["offsets"]
                for start, end in [item["timestamp"]]
                if item["text"].strip()
            ]
        }

    def summarise(self) -> Obj:
        ids = self.model.generate(**self.inputs, max_new_tokens=48, do_sample=False)
        fresh = ids[:, self.inputs["input_ids"].shape[1] :]
        text = self.processor.batch_decode(fresh, skip_special_tokens=True)[0].strip()
        sentences = re.findall(r"[^.!?]+[.!?]", text)
        return {"summary": "".join(sentences[:2]).strip()}
