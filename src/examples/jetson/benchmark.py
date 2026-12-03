"""Time the actual worker on Jetson and issue a separate scripted replay fixture."""

import argparse
import math
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import anyio
from install import fetch

from neuromast.adapters.config import Obj, decode, digest, encode
from neuromast.gateway.driver_host import RX
from neuromast.workers.edge.worker import RESULT, EdgeWorker, load_worker

WARMUP = 4
RUNS = 30


def prepare_input(sample: Path, scratch: Path, scenario: Obj) -> None:
    if scenario["task"] == "ocr":
        card = sample / "label_card.py"
        subprocess.run([sys.executable, str(card), str(scratch / scenario["image"])], check=True)
    if public := scenario.get("public_input"):
        name = scenario["audio" if scenario["task"] == "speech" else "image"]
        fetch(public["url"], scratch / name, public["sha256"])


def command(*args: str) -> str | None:
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def exchange(worker: EdgeWorker, method: str, params: Obj) -> Obj:
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    (raw,) = worker.exchange(encode(request) + b"\n")
    result = decode(raw)
    assert "result" in result, result
    return result["result"]


def write(path: Path, data: Obj) -> None:
    import json

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def board_info(sample: Path) -> Obj:
    board_path = Path("/proc/device-tree/model")
    jetpack = command("dpkg-query", "-W", "-f=${Version}", "nvidia-jetpack")
    if not board_path.is_file() or not jetpack or platform.machine() != "aarch64":
        raise SystemExit("A Jetson with the installed JetPack is required")
    board = board_path.read_text().strip("\0\n")
    power = command("nvpmodel", "-q")
    return {
        "label": "real-run",
        "board": board,
        "board_profile": "Jetson Orin Nano Super 8 GB",
        "jetpack": jetpack,
        "date": datetime.now(UTC).date().isoformat(),
        "command": f"bash examples/jetson/{sample.name}/run-on-jetson.sh",
        "working_directory": "src",
        "power_mode": power.splitlines()[0] if power else None,
    }


def distribution(samples: list[float]) -> Obj:
    return {
        "n": len(samples),
        "median_ms": statistics.median(samples),
        "p90_ms": sorted(samples)[math.ceil(0.9 * len(samples)) - 1],
        "samples_ms": samples,
    }


def benchmark(sample: Path, assets: Path, output: Path, corpus: Path | None) -> None:
    board = board_info(sample)
    config = sample / "worker.json"
    start = time.perf_counter_ns()
    worker = load_worker(config, assets=assets, corpus=corpus)
    cold_ms = (time.perf_counter_ns() - start) / 1e6
    exchange(worker, "hello", {"v": "nm05", "thing": worker.install.config.thing, "rx": RX})

    def read() -> tuple[float, Obj]:
        start = time.perf_counter_ns()
        measured = exchange(worker, "read", {"refs": [RESULT]})
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if measured.get("unknown"):
            # On the public bench fixture, show the cause of any failed observation.
            worker.evaluate()
            raise RuntimeError(measured)
        return elapsed, decode(measured["pack"][0]["vs"].encode())

    first_ms, expected = read()
    for _ in range(WARMUP):
        read()
    timings: list[float] = []
    for _ in range(RUNS):
        elapsed, result = read()
        assert result == expected, "model output changed between reads"
        timings.append(elapsed)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    payload, recorded = worker.evaluate()
    assert payload == expected, "output changed while recording the fixture"
    fixture: Obj = {
        "label": "scripted",
        "note": "Recorded from the real sample run in results.real.json.",
        "model": worker.provenance,
        "inputs": worker.input_digests,
        "outputs": recorded,
    }
    metadata: Obj = {
        **board,
        "model": worker.provenance,
        "pipeline_digest": worker.pipeline_digest,
        "input_label": "scripted",
        "inputs": worker.input_digests,
        "public_input": worker.scenario.data.get("public_input"),
        "cold_load_ms": cold_ms,
        "first_read_ms": first_ms,
        "warmup_reads": WARMUP,
        "warm_latency": distribution(timings),
        "process_peak_rss_mib": peak,
        "gpu": worker.provenance["runtime"]["device"].startswith("cuda:"),
        "output_digest": digest(encode(expected)),
    }
    if sample.name == "zero-shot-shelf":
        pixel = {item["region"]: item["cls"] for item in expected["pixel_baseline"]["items"]}
        metadata["comparison"] = {
            name: {
                "pixel": pixel[name],
                "zero_shot": region["label"],
                "zero_shot_confidence": region["confidence"],
                **region["reference"],
            }
            for name, region in expected["regions"].items()
        }
    output.mkdir(parents=True, exist_ok=True)
    write(output / "results.real.json", metadata)
    write(output / "recorded.json", fixture)
    print(f"{sample.name}: {metadata['warm_latency']['median_ms']:.2f} ms median, real-run")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "assets", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--client", action="store_true", help="Read through the gateway and MCP")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder)
        (scratch / "model").symlink_to(args.assets / "model", target_is_directory=True)
        corpus = None
        scenario = decode((args.sample / "scenario.json").read_bytes())
        prepare_input(args.sample, scratch, scenario)
        if args.client:
            from demo import report, run

            result = anyio.run(run, args.sample, scratch)
            print(report(args.sample, result, scripted=False), end="")
        else:
            if args.sample.name == "local-search":
                from demo import scripted_corpus

                corpus = scratch / "corpus.json"
                scripted_corpus(scratch, corpus)
            benchmark(args.sample, scratch, args.output, corpus)


if __name__ == "__main__":
    main()
