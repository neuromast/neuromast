"""Exercise read-only observations with scripted images and no model runtime."""

import json
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from neuromast.adapters.config import Config, Obj, decode, encode, validator
from neuromast.cli import main
from neuromast.workers.edge.model import Image, Input, Model
from neuromast.workers.edge.vision import Frame, read_image
from neuromast.workers.edge.worker import RESULT, EdgeWorker, Scenario, build_worker

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "jetson" / "detect-objects"
CONFIG = SAMPLE / "worker.json"


def config_data() -> Obj:
    return decode((SAMPLE / "scenario.json").read_bytes())


def setup(tmp: Path, data: Obj) -> Path:
    folder = tmp / "scenario.json"
    folder.write_bytes(encode(data))
    return folder


class Probe:
    def __init__(self, inspect: Callable[[Input], None]):
        self.inspect = inspect
        self.card = Model.read(SAMPLE / "model.json")
        self.calls = 0

    def load(self) -> None:
        pass

    def describe(self) -> Obj:
        return self.card.describe() | {"provenance": "unprovenanced"}

    def infer(self, request: Input) -> Obj:
        self.calls += 1
        self.inspect(request)
        return {
            "detections": [
                {"label": "cat", "score": 0.9},
                {"label": "cat", "score": 0.8},
                {"label": "person", "score": 0.98},
                {"label": "unlisted", "score": 0.7},
            ]
        }


def worker(
    tmp: Path,
    frames: Callable[[], Frame],
    probe: Probe,
    *,
    now: Callable[[], int] = lambda: 20,
    **changes: object,
) -> EdgeWorker:
    scenario = Scenario.read(
        setup(
            tmp,
            config_data()
            | {"crop": [1, 1, 3, 2], "mask": [[1, 0, 2, 2]], "max_age_ms": 10}
            | changes,
        )
    )
    config = Config.load(CONFIG, {"scenario": "string", "model": "string"}, output=False)
    return EdgeWorker(config, scenario, probe, frames=frames, clock=now)


def raw(base: int | None = None) -> Image:
    pixels = bytes(range(25)) if base is None else bytes([base]) * 25
    return Image(5, 5, b"".join(bytes([value]) * 3 for value in pixels))


def must_not_infer(_: Input) -> None:
    pytest.fail("an invalid frame reached the backend")


@pytest.mark.parametrize("missing", ["purpose", "crop", "mask", "retention_s"])
def test_privacy_is_required_before_loading_any_frames(tmp_path: Path, missing: str) -> None:
    inputs = config_data()
    del inputs[missing]
    setup(tmp_path, inputs)
    config = tmp_path / "worker.json"
    config.write_bytes(CONFIG.read_bytes())
    with pytest.raises(ValueError, match="purpose, crop, mask and retention_s"):
        build_worker(config, assets=tmp_path)


@pytest.mark.parametrize(
    "policy",
    [{"purpose": " "}, {"retention_s": 1}, {"mask": []}, {"mask": [[0, 0, 500, 500]]}],
)
def test_invalid_privacy_is_rejected(tmp_path: Path, policy: Obj) -> None:
    with pytest.raises(ValueError):
        Scenario.read(setup(tmp_path, config_data() | policy))


def test_model_receives_only_cropped_and_masked_pixels(tmp_path: Path) -> None:
    def inspect(request: Input) -> None:
        assert request.slot == "crop"
        expected = b"".join(bytes([pixel]) * 3 for pixel in (0, 7, 8, 0, 12, 13))
        assert request.data == Image(3, 2, expected)

    probe = Probe(inspect)
    node = worker(tmp_path, lambda: Frame(raw(), 20), probe)
    reply = node.samples([RESULT])
    assert reply["pack"] and probe.calls == 1
    assert "unknown" not in reply
    assert validator("methods", "#/$defs/samples").is_valid(node.read({"refs": [RESULT]}))


def test_full_frame_crop_never_reaches_infer(tmp_path: Path) -> None:
    node = worker(
        tmp_path,
        lambda: Frame(raw(), 20),
        Probe(must_not_infer),
        crop=[0, 0, 5, 5],
    )
    assert node.samples([RESULT])["unknown"] == [{"n": RESULT, "why": "fault"}]


def test_only_allowlisted_counts_and_provenance_leave_the_worker(tmp_path: Path) -> None:
    node = worker(tmp_path, lambda: Frame(raw(), 20), Probe(lambda _: None))
    (record,) = node.samples([RESULT])["pack"]
    payload = decode(record["vs"].encode())
    assert payload["counts"] == {
        "cat": {"count": 2, "confidence": 0.9},
        "bottle": {"count": 0, "confidence": None},
        "cup": {"count": 0, "confidence": None},
    }
    prop = node.install.installed["properties"][RESULT]
    assert prop["nm:kind"] == "inferred"
    assert payload["model"] == prop["model_provenance"] == node.backend.describe()
    assert payload["model"]["provenance"] == "unprovenanced"
    assert payload["model"]["runtime"] and payload["model"]["digest"].startswith("sha256:")
    assert payload["model"]["licence"] == "Apache-2.0"


def test_people_cannot_be_added_to_the_allowlist(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="allow-list"):
        Scenario.read(setup(tmp_path, config_data() | {"labels": ["cat", "person"]}))


@pytest.mark.parametrize("frame", [Frame(raw(), 9), Frame(raw(), 21)])
def test_stale_or_future_frame_never_reaches_infer(tmp_path: Path, frame: Frame) -> None:
    node = worker(tmp_path, lambda: frame, Probe(must_not_infer))
    assert node.samples([RESULT]) == {
        "pack": [],
        "unknown": [{"n": RESULT, "why": "no_response"}],
    }


def test_inference_finishing_after_freshness_limit_is_unknown(tmp_path: Path) -> None:
    now = 20

    def slow(_: Input) -> None:
        nonlocal now
        now += 11

    node = worker(tmp_path, lambda: Frame(raw(), 20), Probe(slow), now=lambda: now)
    assert node.samples([RESULT])["unknown"] == [{"n": RESULT, "why": "no_response"}]


@pytest.mark.parametrize("cover", [0, 200])
def test_covered_crop_is_unknown(tmp_path: Path, cover: int) -> None:
    node = worker(tmp_path, lambda: Frame(raw(cover), 20), Probe(must_not_infer))
    assert node.samples([RESULT]) == {"pack": [], "unknown": [{"n": RESULT, "why": "blind"}]}


def test_path_to_a_device_is_refused_before_image_import() -> None:
    with pytest.raises(ValueError, match="regular file"):
        read_image(Path("/dev/null"))


def test_write_is_refused_and_no_action_is_advertised(tmp_path: Path) -> None:
    node = worker(tmp_path, lambda: Frame(raw(), 20), Probe(must_not_infer))

    def call(method: str, params: Obj) -> Obj:
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        (reply,) = node.exchange(encode(request) + b"\n")
        return decode(reply)

    hello = {"v": "nm05", "thing": node.install.config.thing, "rx": 65536}
    assert "result" in call("hello", hello)
    assert call("describe", {})["result"]["refs"] == [RESULT]
    assert node.install.actions == {}
    result = call("write", {"ref": RESULT, "args": {"on": True}, "cmd": "x", "rev": 0, "dry": True})
    assert result["error"]["data"]["reason"] == "unsupported"


def test_recorded_worker_passes_stdio_route_checks(tmp_path: Path) -> None:
    command = shlex.join([sys.executable, "-m", "neuromast.workers.edge", "--config", str(CONFIG)])
    output = tmp_path / "report.json"
    args = [
        "conformance",
        "run",
        "--target",
        "stdio:" + command,
        "--thing",
        decode(CONFIG.read_bytes())["thing"],
        "--read-ref",
        RESULT,
        "--json",
        str(output),
    ]
    assert main(args) == 0
    result = json.loads(output.read_text())
    assert {row["id"]: row["verdict"] for row in result["checks"]} == {
        "route/session": "pass",
        "route/describe": "pass",
        "route/read": "pass",
        "route/fixture": "skip",
    }
