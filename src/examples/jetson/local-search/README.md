# Local search

Find related facts and notes with a text model running on the Jetson CPU.

The sample asks “when was the soil last dry?” It embeds a flat export of
facts and notes visible to an observe-only principal. It returns source
record IDs, text and cosine scores. The index lives in memory and the search
runs on the board.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-local-search-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-local-search-light.svg" alt="The Jetson searches the records it is sent; only the top three come back: the local-search pipeline on the Jetson runs the local model sentence-transformers/all-MiniLM-L6-v2 (Apache-2.0, provenanced) and sends only the top three matching records, recorded in the gateway as an inferred fact." width="720">
</picture>

*The Jetson searches the records it is sent; only the top three come back. The model is sentence-transformers/all-MiniLM-L6-v2 under Apache-2.0. The gate replays recorded outputs (scripted); no timing is shown.*

Use the Neuromast gateway and an Orin Nano Super for the real run. The corpus
is scripted gateway history. The replay needs only the gateway and MCP client.

- Local stop without the network. The sample has no physical output. Closing the local process stops search.
- Loss of the agent or provider. Search runs locally and starts no effect.
- Device limits. The installed device advertises no actions and rejects writes.
- Local approval. The sample runs no agent-written routine and uses an observe-only grant.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/local-search/client.py`.

<!-- include: examples/jetson/local-search/output.txt -->
```text
scripted | inferred | fresh
sentence-transformers/all-MiniLM-L6-v2 | Apache-2.0 | provenanced
fact 0.61247: basil soil state: dry at 2026-11-26T18:10:00Z
note 0.46047: watering: watered the basil after checking dry soil at 2026-11-26T18:20:00Z
fact 0.08722: basil lamp state: off at 2026-11-26T18:10:00Z
```

On the Jetson, from `src/`, run `bash examples/jetson/local-search/install.sh`
and then `bash examples/jetson/local-search/run-on-jetson.sh`.
Both ran on the real board. Add `--client` to run the live MCP client.

For a local test of a different query, use the sample venv's Python to run
`client.py` with `--assets` pointing to the installed model's asset directory.
Pass `--query` and, for an owner-selected corpus, `--corpus`. Its JSON
contains `records` with `id`, `kind` (`fact` or `note`) and `text`.
The sample exporter reads the gateway's scoped snapshot and note log.
Keep exports local and under the same access controls as the source data.

Use timestamps from the returned records to answer a time question.
Cosine scores rank related text. The sample has yet to measure recall
on a larger site history or track updates to a running index. [Real timings](results.real.json) · [Model card and digest](model.json)

[All pages](../../../docs/llms.txt)
