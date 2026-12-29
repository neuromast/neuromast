# Set up the Jetson camera worker

Run the camera worker on recorded frames, check it with `neuromast doctor`, then point it at a camera.

**Status.** This tray worker was tested on scripted frames. It reports inferred tray occupancy and limits available evidence to the approved mask. The separate camera benchmark timed live capture without retaining frames. Tray commissioning remains pending. [Tray software run](../concepts/simulated-scripted-real.md#jetson-gate) · [Live camera timing run](../../examples/jetson/camera-check/README.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/edge-model-pipeline-dark.svg">
  <img src="../figures/edge-model-pipeline-light.svg" alt="The raw frame stays on the Jetson; the gateway receives a typed inference. The worker runs a pinned model on a masked crop and sends only the claim with its digest and grade. A separate tray camera can return a masked crop on request with a valid grant and an unexpired evidence handle.">
</picture>

The edge worker keeps frames local. Only the separate tray camera offers evidence. Simulated design.

## Run on recorded frames

After installing the locked dependencies, run `uv run python examples/stories/camera-worker/client.py` from `src/`. An empty `camera` selects scripted frames.

<!-- include: examples/stories/camera-worker/camera.json -->
```json
{
  "thing": "urn:nm:thing:0123456789abcdef",
  "launched_by": "driver_host",
  "config": {"camera": "", "frames": "frames", "calibration": "calibration.json"}
}
```

The scripted calibration names the crop, mask, pockets and empty-tray reference. Rectangles use `[x, y, width, height]`.

<!-- include: examples/stories/camera-worker/calibration.json -->
```json
{
  "purpose": "Check the two tray pockets",
  "indicator": true,
  "empty": "empty.pgm",
  "crop": [0, 0, 8, 6],
  "mask": [[0, 0, 8, 6]],
  "regions": {"left": [0, 0, 4, 6], "right": [4, 0, 4, 6]},
  "min_cov": 0.8,
  "delta": 30,
  "ttl_s": 60
}
```

The [camera-worker story](../../examples/stories/camera-worker/README.md) writes scripted 8 by 6 grey test frames beside these files, starts the worker and checks its route:

<!-- include: examples/stories/camera-worker/client.py -->
```python
"""Run the camera worker on recorded frames, and check its stdio route with `neuromast doctor`.

The frames are 8 by 6 grey test images written here, so this needs no camera and no Jetson.
"""

import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent


def pgm(width: int, height: int, level: int) -> bytes:
    """An 8-bit binary greyscale image of one level."""
    return f"P5\n{width} {height}\n255\n".encode() + bytes([level]) * (width * height)


def main(folder: Path) -> None:
    for name in ("camera.json", "calibration.json"):
        shutil.copy(HERE / name, folder / name)
    (folder / "empty.pgm").write_bytes(pgm(8, 6, 100))  # the owner's empty-tray reference
    (folder / "frames").mkdir()
    (folder / "frames" / "0001.pgm").write_bytes(pgm(8, 6, 100))
    worker = shlex.join([sys.executable, "-m", "neuromast.workers.camera", "--config"])
    target = f"stdio:{worker} {shlex.quote(str(folder / 'camera.json'))}"
    doctor = [sys.executable, "-m", "neuromast.cli", "doctor", "--target", target]
    done = subprocess.run(
        [*doctor, "--read-ref", "tray", "--read-ref", "lens"],
        capture_output=True,
        text=True,
        check=False,
    )
    print(done.stdout, end="")
    assert done.returncode == 0, done.stderr
    assert "PASS  route/read  Each of 2 requested refs appears once." in done.stdout


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        main(Path(scratch))
```

Expect these simulated checks on stdout. Software versions can differ.

<!-- include: examples/stories/camera-worker/output.txt -->
```text
Python 3.13.13 on darwin
PASS  neuromast 0.5.0.dev0
PASS  jsonschema 4.26.0
PASS  mcp 2.3.0
PASS  MCP stdio entry point found
PASS  default vector inputs found
PASS  route/session  Hello and health agree on the current boot.
PASS  route/describe  Describe and health agree on firmware identity.
PASS  route/read  Each of 2 requested refs appears once.
PASS  route/DC-29  Simulated peer credential check passed. Account separation on the deployed OS is unverified without a configured service.
```

## Calibrate for your tray

- `crop` uses full-frame coordinates; `mask` and `regions` use coordinates inside the crop. Only masked pixels leave the worker.
- Each pocket's top and bottom rows must show its fixed rim in `empty`. A changed or dark rim drops that column, and the visible fraction is the coverage.
- Below `min_cov`, a pocket reports `occluded` and no class. If the entire masked frame is dark, `lens` reports `covered` and `tray` is unknown with reason `blind`. Check lighting and the view of the rim. [Scripted coverage checks](../../tests/adapters/test_camera.py)
- `delta` is the grey-level difference, in the scripted range from 1 to 254, at which a pixel counts as changed from `empty`.
- `ttl_s` is how long a capture stays fetchable as evidence, in seconds.
- The owner supplies the empty reference and confirms the camera's indicator at installation.

The pocket test compares each interior with the empty reference. An object that hides only the interior can look like contents. Calibrate on the tray you will use.

## Install on the Jetson

Install the standalone uv binary in `~/.local/bin` first. A stock JetPack image has no `pip` and no `python3-venv`, and adding them needs root.

Then run `uv sync` in `src/` of the repository, and run the worker as in the story, with `--config` naming your file. On 23 November 2026, `uv sync` and `uv run pytest` passed on the Jetson, and a wheel installed with `uv tool install` passed `neuromast doctor` (real run, no camera).

## Connect a live camera

During an owner-authorised session, set `camera` to the verified video device. `/dev/video0` is a scripted example. Live capture needs OpenCV. Check `.venv/bin/python -c "import cv2"` in the worker environment first. If that module is missing, the worker falls back to recordings even with a device configured. Keep the recordings directory empty for a live check. A failed read or the end of the recordings gives `unknown`. Check the selected device and access permissions before retrying.

For model scripts and read-only results, see [First edge model](../tutorials/first-edge-model.md#on-a-jetson).

[All pages](../llms.txt)
