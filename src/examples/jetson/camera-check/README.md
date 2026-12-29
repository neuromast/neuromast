# Camera check

Time live capture and detection with zero frame retention.

The real run on the Jetson Orin Nano Super 8 GB, JetPack 7.2.2-b56,
reported 25 W on 27 Nov 2026. It processed 50 frames at 640 × 480 with
V4L2 MJPG. The camera reported 30 fps. Capture plus detection had a
66.69 ms median and 69.75 ms p90. Observed throughput was 9.14 frames/s.
The run reports timing and allow-listed label counts only.
[Aggregate run record](results.real.json)

The scene was not chosen or confirmed by the owner. The run supports
timing claims only. What was in view is unknown. The camera benchmark
holds each frame in memory, crops it before inference and drops it.
Frames, crops and embeddings never go to disk, logs or any network.
The camera's microphones are never opened.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-camera-check-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-camera-check-light.svg" alt="The camera worker discards frames after use. This scripted test uses synthetic frames and a simulated detector. It reports label counts and timing data to the gateway. The live worker uses Roboflow/rf-detr-nano." width="720">
</picture>

*The live worker uses Roboflow/rf-detr-nano under Apache-2.0. The scripted check uses synthetic frames and a simulated detector.*

Use an Orin Nano Super and a Logitech C920 for the real run. The
purpose, centre crop, mask, allowed labels and zero retention are set
in the configuration file. For a future live run, the owner chooses
the scene before capture. [Capture configuration](scenario.json)

- Local stop without the network. Closing the process stops reads. The sample has no physical output.
- Loss of the agent or provider. The local process observes only. Equipment authority stays with the owner.
- Device limits. The sample exposes no write action and controls no equipment.
- Local approval. The sample runs no agent-written routine.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/camera-check/client.py`.

<!-- include: examples/jetson/camera-check/output.txt -->
```text
scripted | inferred | fresh
Roboflow/rf-detr-nano | Apache-2.0 | provenanced
50 synthetic frames processed
bottle: 0
cup: 50
book: 0
```

On the Jetson, from `src/`, run `bash examples/jetson/camera-check/install.sh`
and then `bash examples/jetson/camera-check/run-on-jetson.sh`.
Both ran on the real board.
[Real timings](results.real.json) · [Model card and digest](model.json)

There is no replay fixture from the camera. The scripted MCP check
runs the same crop and timing loop with synthetic frames and a fake
detector. The label counts in its output are scripted.
[Camera boundary tests](../../../tests/workers_edge/test_capture.py)

[All pages](../../../docs/llms.txt)
