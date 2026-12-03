"""The scripted MCP clients and the board records are checked without model libraries."""

import base64
import math
import statistics
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from neuromast.adapters.config import decode, digest, encode
from neuromast.gateway.driver_host import RX
from neuromast.workers.edge.model import Model
from neuromast.workers.edge.worker import RESULT, load_worker

SRC = Path(__file__).resolve().parents[2]
SAMPLES = SRC / "examples" / "jetson"
NAMES = (
    "detect-objects",
    "local-search",
    "zero-shot-shelf",
    "read-a-label",
    "voice-note",
    "summarise-facts",
)
CAMERA = "camera-check"


@pytest.mark.parametrize("name", (*NAMES, CAMERA))
def test_jetson_client_replays_the_model_through_gateway_and_mcp(name: str) -> None:
    sample = SAMPLES / name
    proc = subprocess.run(
        [sys.executable, str(sample / "client.py")],
        cwd=SRC,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == (sample / "output.txt").read_text()


@pytest.mark.parametrize("name", NAMES)
def test_jetson_real_results_and_recorded_fixtures_have_matching_provenance(name: str) -> None:
    sample = SAMPLES / name
    layout = tomllib.loads((sample / "sample.toml").read_text())
    assert layout["label"] == "scripted" and not layout["acts"]
    measurement = decode((sample / "results.real.json").read_bytes())
    recorded = decode((sample / "recorded.json").read_bytes())
    provenance = Model.read(sample / "model.json").describe()
    assert provenance["licence"] in {"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause"}
    assert measurement["label"] == "real-run"
    assert recorded["label"] == "scripted"
    assert "real sample run" in recorded["note"]
    assert measurement["model"] == recorded["model"] == provenance
    assert measurement["inputs"] == recorded["inputs"]
    assert measurement["date"] == "2026-11-27"
    assert measurement["jetpack"].startswith("7.2.2")
    assert "Orin Nano" in measurement["board_profile"]
    assert measurement["command"] == f"bash examples/jetson/{name}/run-on-jetson.sh"
    warm = measurement["warm_latency"]
    assert len(warm["samples_ms"]) == warm["n"] >= 20
    assert warm["median_ms"] == statistics.median(warm["samples_ms"])
    assert warm["p90_ms"] == sorted(warm["samples_ms"])[math.ceil(warm["n"] * 0.9) - 1]
    assert measurement["cold_load_ms"] > 0 and measurement["process_peak_rss_mib"] > 0
    assert measurement["gpu"] is (name not in {"local-search", "read-a-label"})


def test_shelf_embeddings_fit_the_gateway_stdio_receive_limit() -> None:
    sample = SAMPLES / "zero-shot-shelf"
    node = load_worker(sample / "worker.json")
    node.dispatch("hello", {"thing": node.install.config.thing, "rx": RX})
    request = {"jsonrpc": "2.0", "id": 1, "method": "read", "params": {"refs": [RESULT]}}
    (frame,) = node.exchange(encode(request) + b"\n")
    assert len(frame) <= RX
    result = decode(frame)["result"]
    value = decode(result["pack"][0]["vs"].encode())
    assert set(value["regions"]) == {"left", "right"}
    assert [item["cls"] for item in value["pixel_baseline"]["items"]] == ["empty", "occupied"]
    fixture = decode((sample / "recorded.json").read_bytes())
    for name in ("left", "right"):
        embedding = value["regions"][name]["embedding"]
        assert embedding["format"] == "base64-float16-le"
        assert embedding["dimensions"] == 768
        decoded = struct.unpack("<768e", base64.b64decode(embedding["data"], validate=True))
        assert list(decoded) == fixture["outputs"][name]["embedding"]


def test_shelf_distances_use_the_same_empty_pocket_and_preserve_the_zero_shot_miss() -> None:
    sample = SAMPLES / "zero-shot-shelf"
    payload, recorded = load_worker(sample / "worker.json").evaluate()
    comparison = decode((sample / "results.real.json").read_bytes())["comparison"]
    pixels = {row["region"]: row["cls"] for row in payload["pixel_baseline"]["items"]}
    for name, target in (("left", "empty"), ("right", "occupied")):
        row = payload["regions"][name]
        actual = recorded[name]["embedding"]
        reference = recorded[f"reference:{name}"]["embedding"]
        dot = sum(a * b for a, b in zip(actual, reference, strict=True))
        distance = 1 - dot / (math.hypot(*actual) * math.hypot(*reference))
        assert row["reference"]["distance"] == pytest.approx(distance, abs=0.0000005)
        assert row["reference"]["label"] == pixels[name] == target
        assert row["label"] == "occupied pocket"
        assert comparison[name] == {
            "pixel": pixels[name],
            "zero_shot": row["label"],
            "zero_shot_confidence": row["confidence"],
            **row["reference"],
        }


def test_real_camera_record_has_aggregate_evidence_only() -> None:
    sample = SAMPLES / CAMERA
    result = decode((sample / "results.real.json").read_bytes())
    settings = decode((sample / "scenario.json").read_bytes())
    assert not (sample / "recorded.json").exists()
    assert result["label"] == "real-run"
    assert result["frames"] == settings["frames"] == 50
    assert result["device"] == "/dev/video0"
    assert result["scenario_digest"] == digest(encode(settings))
    assert result["crop"] == settings["crop"]
    assert result["retention_s"] == 0
    assert result["model"] == Model.read(sample / "model.json").describe()
    assert set(result["label_counts"]) == set(settings["labels"]) == {"bottle", "cup", "book"}
    assert all(type(count) is int and count >= 0 for count in result["label_counts"].values())
    assert result["negotiated_format"] == {
        "backend": "V4L2",
        "width": 640,
        "height": 480,
        "fourcc": "MJPG",
        "reported_fps": 30.0,
    }
    for key in ("capture_ms", "crop_and_detection_ms", "capture_plus_detection_ms"):
        timing = result[key]
        assert len(timing["samples_ms"]) == timing["n"] == result["frames"]
        assert all(sample_ms > 0 for sample_ms in timing["samples_ms"])
        assert timing["median_ms"] == statistics.median(timing["samples_ms"])
        assert timing["p90_ms"] == sorted(timing["samples_ms"])[44]
    assert result["observed_fps"] == pytest.approx(50_000 / result["series_ms"])
    assert result["scene_owner_confirmed"] is False


def test_comparison_figures_match_the_real_records() -> None:
    page = (SAMPLES / "README.md").read_text()
    lines = page.splitlines()
    environment = next(line for line in lines if line.startswith("| **Real runs**"))
    rows = [line.split("|")[1:-1] for line in lines if line.startswith("| [")]
    assert len(rows) == len(NAMES) + 1
    peaks: dict[str, float] = {}
    for link, model, licence, _, median, rss, _ in rows:
        name = link.strip().split("]", 1)[0][1:]
        assert name in (*NAMES, CAMERA)
        result = decode((SAMPLES / name / "results.real.json").read_bytes())
        context = (
            f"{result['board_profile']} · JetPack {result['jetpack']} · "
            f"{result['power_mode'].split(': ', 1)[1].replace('W', ' W')} · {result['date']}"
        )
        assert context in environment
        latency = result["capture_plus_detection_ms" if name == CAMERA else "warm_latency"]
        peak = peaks[name] = result["process_peak_rss_mib"]
        device = "GPU" if result["model"]["runtime"]["device"].startswith("cuda:") else "CPU"
        assert model.strip() == f"{result['model']['id']} ({device})"
        assert licence.strip() == result["model"]["licence"]
        assert median.strip() == f"{latency['median_ms']:,.2f} ms"
        assert rss.strip() == f"{peak:,.0f} MiB"
    assert set(peaks) == set((*NAMES, CAMERA))
    for group in (
        ("local-search", "read-a-label"),
        ("detect-objects", "local-search", "read-a-label"),
    ):
        peak = sum(peaks[name] for name in group)
        assert f"{' + '.join(group)} totals {peak:,.0f} MiB" in page
