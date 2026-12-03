"""Verify the model-output boundary without model libraries."""

from pathlib import Path

import pytest

from neuromast.adapters.config import Obj
from neuromast.workers.edge.language import Language, speech_fact, summary_fact
from neuromast.workers.edge.model import Model
from neuromast.workers.edge.worker import build_worker

SAMPLES = Path(__file__).resolve().parents[2] / "examples" / "jetson"


def test_ocr_does_not_publish_a_guess_below_the_threshold() -> None:
    worker = build_worker(SAMPLES / "read-a-label" / "worker.json")
    fact, recorded = worker.read_tokens(
        {
            "top": {"text": "NEUROMAST", "confidence": 0.85},
            "bottom": {"text": "A17", "confidence": 0.84},
        }
    )
    assert fact["tokens"] == {
        "top": {"status": "read", "text": "NEUROMAST", "confidence": 0.85},
        "bottom": {"status": "unread", "text": None, "confidence": 0.84},
    }
    assert recorded["bottom"] == {"text": "", "confidence": 0.84}


def test_transcript_rejects_backwards_segment_times() -> None:
    with pytest.raises(ValueError, match="transcript segment"):
        speech_fact(
            {
                "segments": [
                    {"start_s": 0.0, "end_s": 2.5, "text": "First"},
                    {"start_s": 2.0, "end_s": 4.0, "text": "Second"},
                ]
            }
        )


def test_voice_note_refuses_a_device_before_opening_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> int:
        pytest.fail("voice note tried to open a device")

    sample = SAMPLES / "voice-note"
    worker = Language(Model.read(sample / "model.json"), sample, {"audio": "/dev/null"})
    with monkeypatch.context() as patch:
        patch.setattr("neuromast.workers.edge.language.os.open", fail)
        with pytest.raises(ValueError, match="regular WAV"):
            worker.audio_inputs()


@pytest.mark.parametrize("text", ["One sentence.", "One. Two. Three.", "One. Two. Fragment"])
def test_summary_requires_two_complete_sentences(text: str) -> None:
    with pytest.raises(ValueError, match="two complete sentences"):
        summary_fact({"summary": text}, {})


def test_summary_exposes_sources_and_stays_inferred() -> None:
    node = build_worker(SAMPLES / "summarise-facts" / "worker.json")
    facts = node.scenario.data["facts"]
    expected: Obj = {"summary": "Soil is dry. The lamp is off."}
    assert summary_fact(expected, node.scenario.data) == {
        **expected,
        "source_facts": facts,
        "use": "advisory",
    }
    assert node.install.installed["properties"]["edge_result"]["nm:kind"] == "inferred"
    assert node.install.actions == {}
