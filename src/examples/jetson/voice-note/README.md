# Voice note

Transcribe a short public clip locally with segment timestamps.

Whisper tiny.en returns the transcript and the model's segment start and end
times as an inferred fact. The timestamps refer to the clip. The microphone
is never opened because the sample uses a public clip and collects no
room audio.

## Parts and safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../../docs/figures/pipeline-jetson-voice-note-dark.svg">
  <img src="../../../docs/figures/pipeline-jetson-voice-note-light.svg" alt="A transcript keeps its place in the recording. The Jetson worker runs openai/whisper-tiny.en locally and sends the transcript and each segment's start and end to the gateway as an inferred fact. It never opens a microphone." width="720">
</picture>

*The live worker uses openai/whisper-tiny.en under Apache-2.0. Scripted replay uses recorded model outputs.*

Use the Neuromast gateway and an Orin Nano Super for the real run. The
board downloads the public-domain US inaugural-address excerpt from
the upstream whisper.cpp release and removes the temporary copy on exit.
The sample verifies its SHA-256 before decoding.
[Fixture source](https://github.com/ggml-org/whisper.cpp/blob/v1.9.6/samples/jfk.wav)
· [Recording rights](https://commons.wikimedia.org/wiki/File:JFK_inaugural_address.ogg)

- Local stop without the network. Closing the process stops reads. The sample has no physical output.
- Loss of the agent or provider. The local process observes only. Equipment authority stays with the owner.
- Device limits. The sample exposes no write action and controls no equipment.
- Local approval. The sample runs no agent-written routine.

## Run

From `src/`, replay through the gateway and MCP with
`uv run python examples/jetson/voice-note/client.py`.

<!-- include: examples/jetson/voice-note/output.txt -->
```text
scripted | inferred | fresh
openai/whisper-tiny.en | Apache-2.0 | provenanced
0.00s-8.00s: And so my fellow Americans ask not what your country can do for you
8.00s-11.00s: ask what you can do for your country.
```

On the Jetson, from `src/`, run `bash examples/jetson/voice-note/install.sh`
and then `bash examples/jetson/voice-note/run-on-jetson.sh`.
Both ran on the real board. Add `--client` for a live MCP read.
[Real timings](results.real.json) · [Model card and digest](model.json)

The real run covers a short English recording. Transcription and segment
accuracy on other clips remain unverified. Treat the transcript as world text.

[All pages](../../../docs/llms.txt)
