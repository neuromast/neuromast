# Read your first edge model result

Read recorded object counts, compare shelf methods and search saved facts through a local edge worker.

**Status.** Scripted recorded backend and simulated gateway facts. Run the replay on any machine with the locked Python environment. The clients need no camera, model weights, GPU or cloud account. Each client closes its worker and removes its temporary files when it exits.

From a shell, open `src/`, the folder with `pyproject.toml`. Install uv and Python 3.11 or later, the scripted minimum. Run `uv sync --locked`. The first sync may download dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

## Read allowed object counts

Run `uv run python examples/jetson/detect-objects/client.py`. The client reads `edge_result` through `nm_observe`, the gateway's fact-reading tool. It shows the state (`fresh`), kind (`inferred`) and model ID, licence and provenance grade. The raw fact also marks its simulated origin.

<!-- include: examples/jetson/detect-objects/output.txt -->
```text
scripted | inferred | fresh
Roboflow/rf-detr-nano | Apache-2.0 | provenanced
cat: 1 (confidence 0.9341)
bottle: 0 (confidence none)
cup: 0 (confidence none)
```

The model only sees the masked crop. The worker returns counts and confidence for the allowed labels. A covered crop can yield `unknown`. A fresh zero means the model found no instances of that label in usable input. [Read fact states](../concepts/facts-and-evidence.md#read-time-and-state)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/edge-model-pipeline-dark.svg">
  <img src="../figures/edge-model-pipeline-light.svg" alt="The raw frame stays on the Jetson; the gateway receives a typed inference: inside the worker a frame is cropped and masked, a pinned local model runs, and only a typed claim crosses to the gateway as an inferred fact with digest and grade, with a masked crop leaving only on request through an expiring handle a grant allows." width="720">
</picture>

In these read-only samples, the gateway receives typed results. Frames stay local and image workers keep no frames. [Camera controls and evidence access](../safety.md#cameras-and-models)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/pipeline-jetson-detect-objects-dark.svg">
  <img src="../figures/pipeline-jetson-detect-objects-light.svg" alt="Only typed counts for allowed labels leave the Jetson; the frame never does: the detect-objects pipeline on the Jetson runs the local model Roboflow/rf-detr-nano (Apache-2.0, provenanced) and sends only counts and confidence for its allowed labels, recorded in the gateway as an inferred fact." width="720">
</picture>

## Compare three methods on a scripted shelf

Run `uv run python examples/jetson/zero-shot-shelf/client.py`. Compare a pixel change check, a zero-shot label chosen from text prompts and the model's distance from the same pocket's empty reference.

<!-- include: examples/jetson/zero-shot-shelf/output.txt -->
```text
scripted | inferred | fresh
google/siglip-base-patch16-224 | Apache-2.0 | provenanced
left: pixel empty | zero-shot occupied pocket (0.8670) | reference empty (distance 0.000000, threshold 0.10)
right: pixel occupied | zero-shot occupied pocket (0.9598) | reference occupied (distance 0.403606, threshold 0.10)
```

The scripted left pocket shows why the comparison matters. The pixel check and the empty reference both say empty, while the zero-shot label says occupied. The recorded right pocket agrees across methods. For a fixed camera, a same-pocket empty reference gives you a baseline to check the label against. Site accuracy still needs a local evaluation.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/pipeline-jetson-zero-shot-shelf-dark.svg">
  <img src="../figures/pipeline-jetson-zero-shot-shelf-light.svg" alt="Every fixed pocket gets a model check and a pixel check; no pixels leave: the zero-shot-shelf pipeline on the Jetson runs the local model google/siglip-base-patch16-224 (Apache-2.0, provenanced) and sends only a label, score and embedding per pocket beside a pixel check, recorded in the gateway as an inferred fact." width="720">
</picture>

## Find a prior fact or note

Run `uv run python examples/jetson/local-search/client.py`. The worker turns facts, notes and the query into numeric vectors called embeddings. It ranks records by similarity to the query and returns their text, types and scores. The result remains an inferred fact.

<!-- include: examples/jetson/local-search/output.txt -->
```text
scripted | inferred | fresh
sentence-transformers/all-MiniLM-L6-v2 | Apache-2.0 | provenanced
fact 0.61247: basil soil state: dry at 2026-11-26T18:10:00Z
note 0.46047: watering: watered the basil after checking dry soil at 2026-11-26T18:20:00Z
fact 0.08722: basil lamp state: off at 2026-11-26T18:10:00Z
```

The scripted soil fact ranks first, with the watering note next. Open the underlying fact or note to check its time and source before using it. [Read a fact's source](../concepts/facts-and-evidence.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/pipeline-jetson-local-search-dark.svg">
  <img src="../figures/pipeline-jetson-local-search-light.svg" alt="The Jetson searches the records it is sent; only the top three come back: the local-search pipeline on the Jetson runs the local model sentence-transformers/all-MiniLM-L6-v2 (Apache-2.0, provenanced) and sends only the top three matching records, recorded in the gateway as an inferred fact." width="720">
</picture>

## On a Jetson

Use a Jetson Orin Nano Super with the JetPack setup in the [real comparison record](../../examples/jetson/README.md#choose-by-need). The installers need uv, the scripted `/usr/bin/python3.12` interpreter, network access and space for model weights. Run the install and run commands from `src/`, one sample at a time. The shown runner flag makes a live MCP read on the sample's public or scripted input. Omit `--client` to run the benchmark and write its result under `~/neuromast-edge/w1/results/`.

| Sample | Install | Run a live MCP read | Measured output |
| --- | --- | --- | --- |
| Object detection | [`bash examples/jetson/detect-objects/install.sh`](../../examples/jetson/detect-objects/install.sh) | [`bash examples/jetson/detect-objects/run-on-jetson.sh --client`](../../examples/jetson/detect-objects/run-on-jetson.sh) | [Real run](../../examples/jetson/detect-objects/results.real.json) |
| Shelf comparison | [`bash examples/jetson/zero-shot-shelf/install.sh`](../../examples/jetson/zero-shot-shelf/install.sh) | [`bash examples/jetson/zero-shot-shelf/run-on-jetson.sh --client`](../../examples/jetson/zero-shot-shelf/run-on-jetson.sh) | [Real run](../../examples/jetson/zero-shot-shelf/results.real.json) |
| Local search | [`bash examples/jetson/local-search/install.sh`](../../examples/jetson/local-search/install.sh) | [`bash examples/jetson/local-search/run-on-jetson.sh --client`](../../examples/jetson/local-search/run-on-jetson.sh) | [Real run](../../examples/jetson/local-search/results.real.json) |

Compare real latency and peak memory in the [Jetson comparison table](../../examples/jetson/README.md#choose-by-need). A live camera is a separate owner-reviewed setup. Set its purpose, crop, mask and zero frame retention before opening the camera. [Set up the camera worker](../guides/set-up-the-jetson-camera-worker.md)

[Docs home](../index.md) · [All samples](../samples.md) · [All pages](../llms.txt)
