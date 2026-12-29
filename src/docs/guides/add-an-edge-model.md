# Add an edge model

Configure a read-only edge worker and read an inferred fact through MCP using the recorded backend.

## Set the camera policy first

Before opening any camera or reading a frame, the owner sets a specific purpose, a crop, a mask and a retention limit. Keep the field of view off people. Allow only the objects needed for the task. Configure the crop and mask in the [scenario](../../examples/jetson/detect-objects/scenario.json). Image workers require zero frame retention as a scripted policy.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/edge-model-pipeline-dark.svg">
  <img src="../figures/edge-model-pipeline-light.svg" alt="The raw frame stays on the Jetson; the gateway receives a typed inference. The worker runs a pinned model on a masked crop and sends only the claim with its digest and grade. A separate tray camera can return a masked crop on request with a valid grant and an unexpired evidence handle.">
</picture>

The edge worker keeps frames local. Only the separate tray camera offers evidence. Simulated design.

The worker crops and masks before inference. The edge worker emits typed claims and keeps frames local. For the separate tray camera, an evidence grant can allow retrieval of a masked crop by an expiring handle. [Camera and model controls](../safety.md#cameras-and-models)

## Pin the model and read its grade

In the [model manifest](../../examples/jetson/detect-objects/model.json), record the model ID, pinned source, weights digest, licence, provenance grade, input format and runtime. Check the licence for your intended use. The [worker configuration](../../examples/jetson/detect-objects/worker.json) names the scenario and model manifest.

A `provenanced` result identifies the pinned model and its metadata. Read the grade with the claim. The draft bars an actor grant from binding to an `unprovenanced` model. This worker reports the grade, exports no actions and rejects writes. A notification rule that uses an inferred result needs [local approval of its digest](arm-a-trigger.md#choose-the-input-and-route).

## Read the recorded result

From `src/`, run `uv sync --locked` and `uv run python examples/jetson/detect-objects/client.py`. The recorded backend works in the locked environment without a Jetson, a camera, the model weights or a GPU.

Expected scripted output:

<!-- include: examples/jetson/detect-objects/output.txt -->
```text
scripted | inferred | fresh
Roboflow/rf-detr-nano | Apache-2.0 | provenanced
cat: 1 (confidence 0.9341)
bottle: 0 (confidence none)
cup: 0 (confidence none)
```

The client reads `edge_result` through `nm_observe`. Check `state` and `kind` before reading the typed payload. The detector returns label counts, confidence and model metadata. The fact remains `inferred`. If the state is `unknown`, check source freshness and crop coverage before drawing conclusions. A covered crop and a fresh zero count convey different observations. [Fact fields](../reference/tools/nm_observe.md) · [Recorded client check](../../tests/samples/test_jetson_samples.py)

Choose a model for your task using the [Jetson comparison table](../../examples/jetson/README.md).

[All pages](../llms.txt)
