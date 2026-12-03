# Zero-shot shelf

Compare pixel difference, zero-shot labels and embedding distance on one scripted tray.

A scripted scene places part of the public Chelsea image inside a tray
pocket. SigLIP reports a label, a score and an embedding for each fixed
masked region. The existing camera worker compares the same scene with its
scripted empty reference. SigLIP also compares each pocket with the matching
pocket in that same reference using cosine distance. The configured scripted
threshold is 0.10. It was set before the real run and held fixed.

In the real run on the scripted scene, pixel difference and reference distance
called the left pocket empty. The zero-shot label still called it occupied.
All methods called the right pocket occupied.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-zero-shot-shelf-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-zero-shot-shelf-light.svg" alt="Every fixed pocket gets a model check and a pixel check; no pixels leave: the zero-shot-shelf pipeline on the Jetson runs the local model google/siglip-base-patch16-224 (Apache-2.0, provenanced) and sends only a label, score and embedding per pocket beside a pixel check, recorded in the gateway as an inferred fact." width="720">
</picture>

*Every fixed pocket gets a model check and a pixel check; no pixels leave. The model is google/siglip-base-patch16-224 under Apache-2.0. The gate replays recorded outputs (scripted); no timing is shown.*

Use an Orin Nano Super and a Neuromast gateway for the real run. The Chelsea
photograph is CC0. The tray scene and its replay use no attached camera.
[Fixture licence](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.chelsea)

- Local stop without the network. The sample has no physical output. Closing the local process stops reads.
- Loss of the agent or provider. Inference runs locally and cannot leave equipment on.
- Device limits. The installed device advertises no actions and rejects writes.
- Local approval. The sample runs no agent-written routine. The owner configures the purpose, crop, mask and retention before any frame is read.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/zero-shot-shelf/client.py`.

<!-- include: examples/jetson/zero-shot-shelf/output.txt -->
```text
scripted | inferred | fresh
google/siglip-base-patch16-224 | Apache-2.0 | provenanced
left: pixel empty | zero-shot occupied pocket (0.8670) | reference empty (distance 0.000000, threshold 0.10)
right: pixel occupied | zero-shot occupied pocket (0.9598) | reference occupied (distance 0.403606, threshold 0.10)
```

On the Jetson, from `src/`, run `bash examples/jetson/zero-shot-shelf/install.sh`
and then `bash examples/jetson/zero-shot-shelf/run-on-jetson.sh`.
Both ran on the real board. Add `--client` to read live model results over MCP.
[Real timings](results.real.json) · [Model card and digest](model.json)

Zero-shot scores are relative to the configured prompts. All results are advisory.
Use held-out tray images to calibrate prompts, thresholds and occlusion.
The benchmark covers the full read, including both pockets, the pixel comparison and the cosine distances. The reference vectors are computed once during model setup.

The MCP result carries each embedding as base64-encoded little-endian
float16 values. Decode `embedding.data` and use `embedding.dimensions` for
the vector length.

[All pages](../../../docs/llms.txt)
