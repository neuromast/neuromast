# Detect objects

Read counts and confidence for allowed object labels on the Jetson.

RF-DETR Nano sees only the configured crop after the mask is applied. The
worker reports `inferred` counts for cat, bottle and cup. Confidence is the
highest retained detection score for that class. A zero count has no confidence.
A stale source or a dark or flat covered crop produces `unknown`.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-detect-objects-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-detect-objects-light.svg" alt="Only typed counts for allowed labels leave the Jetson; the frame never does: the detect-objects pipeline on the Jetson runs the local model Roboflow/rf-detr-nano (Apache-2.0, provenanced) and sends only counts and confidence for its allowed labels, recorded in the gateway as an inferred fact." width="720">
</picture>

*Only typed counts for allowed labels leave the Jetson; the frame never does. The model is Roboflow/rf-detr-nano under Apache-2.0. The gate replays recorded outputs (scripted); no timing is shown.*

Use the Neuromast gateway and an Orin Nano Super for the real run. The input
is the public Chelsea photograph, licensed CC0. The replay uses recorded
outputs on the Mac without a camera or model runtime. [Fixture licence](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.chelsea)

- Local stop without the network. The sample has no physical output. Closing the local process stops reads.
- Loss of the agent or provider. Inference runs locally and cannot leave equipment on.
- Device limits. The installed device advertises no actions and rejects writes.
- Local approval. The sample runs no agent-written routine. The owner configures the purpose, crop, mask and retention before any frame is read.

See the checks in `tests/workers_edge/test_worker.py::test_model_receives_only_cropped_and_masked_pixels` and
`tests/workers_edge/test_worker.py::test_write_is_refused_and_no_action_is_advertised`.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/detect-objects/client.py`.

<!-- include: examples/jetson/detect-objects/output.txt -->
```text
scripted | inferred | fresh
Roboflow/rf-detr-nano | Apache-2.0 | provenanced
cat: 1 (confidence 0.9341)
bottle: 0 (confidence none)
cup: 0 (confidence none)
```

On the Jetson, from `src/`, run `bash examples/jetson/detect-objects/install.sh`
and then `bash examples/jetson/detect-objects/run-on-jetson.sh`.
Both ran on the real board. Add `--client` to read a live model result over MCP.
The board report and the exact model metadata are in the sample folder. [Real timings](results.real.json) · [Model card and digest](model.json)

The fastest detector in the R2 comparison used AGPL weights. This sample
uses Apache-2.0 weights, with longer warm latency. Results on an installed
shelf, small objects, partial occlusion and changed lighting need site trials.

[All pages](../../../docs/llms.txt)
