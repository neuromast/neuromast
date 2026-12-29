# Summarise facts

Ask a small local language model for a two-sentence summary of typed facts.

Qwen receives a bounded list of typed facts. The result carries the
model's provenance grade and the facts it used. A summary is an inferred
claim. Only the underlying measurements carry measurement evidence.
A summary may never satisfy a condition for a rule that acts.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-summarise-facts-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-summarise-facts-light.svg" alt="A summary carries the facts it used. The Jetson worker runs Qwen/Qwen2.5-0.5B-Instruct locally and sends two sentences with the source facts to the gateway as an inferred fact. A summary cannot trigger an action." width="720">
</picture>

*The live worker uses Qwen/Qwen2.5-0.5B-Instruct under Apache-2.0. Scripted replay uses recorded model outputs.*

Use the Neuromast gateway and an Orin Nano Super for the real run. The
sample supplies a scripted list with each fact's reference, kind, state and value.
No camera or microphone is used.

- Local stop without the network. Closing the process stops reads. The sample has no physical output.
- Loss of the agent or provider. The local process observes only. Equipment authority stays with the owner.
- Device limits. The sample exposes no write action and controls no equipment.
- Local approval. The sample runs no agent-written routine.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/summarise-facts/client.py`.

<!-- include: examples/jetson/summarise-facts/output.txt -->
```text
scripted | inferred | fresh
Qwen/Qwen2.5-0.5B-Instruct | Apache-2.0 | provenanced
The soil is dry. The lamp is off.
Sources: soil, lamp
```

On the Jetson, from `src/`, run `bash examples/jetson/summarise-facts/install.sh`
and then `bash examples/jetson/summarise-facts/run-on-jetson.sh`.
Both ran on the real board. Add `--client` for a live MCP read.
[Real timings](results.real.json) · [Model card and digest](model.json)

The real run covers the supplied facts. Check the summary against the
source facts before quoting it. Accuracy on other inputs remains unverified.

[All pages](../../../docs/llms.txt)
