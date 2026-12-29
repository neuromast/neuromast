# Read a label

Read fixed printed tokens on a generated card.

PaddleOCR reads the fixed regions of a card drawn by `label_card.py`.
The fact carries the token and confidence for each region. A token below
the scripted confidence threshold of 0.85 is unread. The worker keeps the
score and omits the guessed text. OCR output is untrusted world text.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-read-a-label-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-read-a-label-light.svg" alt="The worker withholds low-confidence text from the agent. The Jetson worker runs PaddlePaddle/PP-OCRv6-small locally and sends each region's status, confidence and any accepted text to the gateway as an inferred fact. Treat accepted text as untrusted." width="720">
</picture>

*The live worker uses PaddlePaddle/PP-OCRv6-small under Apache-2.0. Scripted replay uses recorded model outputs.*

Use the Neuromast gateway and an Orin Nano Super for the real run. The card
is generated in a temporary directory from fixed tokens. It contains no photograph.

- Local stop without the network. Closing the process stops reads. The sample has no physical output.
- Loss of the agent or provider. The local process observes only. Equipment authority stays with the owner.
- Device limits. The sample exposes no write action and controls no equipment.
- Local approval. The sample runs no agent-written routine.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/read-a-label/client.py`.

<!-- include: examples/jetson/read-a-label/output.txt -->
```text
scripted | inferred | fresh
PaddlePaddle/PP-OCRv6-small | Apache-2.0 | provenanced
top: NEUROMAST (confidence 0.9999)
bottom: A17 (confidence 1.0000)
```

On the Jetson, from `src/`, run `bash examples/jetson/read-a-label/install.sh`
and then `bash examples/jetson/read-a-label/run-on-jetson.sh`.
Both ran on the real board. Add `--client` for a live MCP read.
[Real timings](results.real.json) · [Model card and digest](model.json)

The real run checks this font, layout and contrast. Check other cards,
small print, glare and obscured regions before relying on the worker.
The gate exercises the unread outcome without a model runtime.
[Test for unread tokens](../../../tests/workers_edge/test_language.py)

[All pages](../../../docs/llms.txt)
