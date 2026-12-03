# Jetson edge models

Choose a local sample and read its inferred results through the Neuromast gateway and MCP.

## Choose by need

For offline samples, the median includes a warm worker read. For the camera
check, it includes capture, masking and detection. Peak RSS is the process
high-water mark. The board ran one model at a time.

| Sample | Model | Licence | Input | Real median | Real peak RSS | Use |
|---|---|---|---|---:|---:|---|
| **Real runs** | Jetson Orin Nano Super 8 GB · JetPack 7.2.2-b56 · 25 W · 2026-11-27 | | | | | |
| [detect-objects](detect-objects/README.md) | Roboflow/rf-detr-nano (GPU) | Apache-2.0 | Masked public photo | 94.28 ms | 1,712 MiB | Count allow-listed classes |
| [zero-shot-shelf](zero-shot-shelf/README.md) | google/siglip-base-patch16-224 (GPU) | Apache-2.0 | Scripted tray and empty reference | 185.62 ms | 1,864 MiB | Compare a fixed region with an empty reference |
| [local-search](local-search/README.md) | sentence-transformers/all-MiniLM-L6-v2 (CPU) | Apache-2.0 | Scripted facts, notes and query | 6.27 ms | 153 MiB | Find a past fact or note by meaning |
| [read-a-label](read-a-label/README.md) | PaddlePaddle/PP-OCRv6-small (CPU) | Apache-2.0 | Generated printed card | 317.00 ms | 181 MiB | Read print with a confidence cutoff |
| [voice-note](voice-note/README.md) | openai/whisper-tiny.en (GPU) | Apache-2.0 | Public short English clip | 530.88 ms | 1,551 MiB | Transcribe a voice note with segment times |
| [summarise-facts](summarise-facts/README.md) | Qwen/Qwen2.5-0.5B-Instruct (GPU) | Apache-2.0 | Scripted typed facts | 983.79 ms | 2,588 MiB | Summarise facts with source records |
| [camera-check](camera-check/README.md) | Roboflow/rf-detr-nano (GPU) | Apache-2.0 | Live video centre crop | 66.69 ms | 1,709 MiB | Measure capture and inference latency |

## What fits in 8 GB together

Treat the real process peaks above as a first budget for services on the
Jetson Orin Nano Super 8 GB, JetPack 7.2.2-b56, at 25 W on 2026-11-27.

- local-search + read-a-label totals 335 MiB from separate real runs.
- detect-objects + local-search + read-a-label totals 2,047 MiB from separate real runs.

These sums suggest CPU search and OCR as companions for a resident detector.
The GPU shares the board's RAM. Allow room for CUDA allocations, the OS
and the gateway. Concurrent residency and peak load still need testing.

From `src/`, run a sample's `client.py` with `uv run python` to replay it
through MCP. The fact is marked simulated and the output is labelled
scripted. On the Jetson, run `install.sh` then `run-on-jetson.sh` in each
sample. Add `--client` to the offline samples for a live MCP read.
The model libraries stay outside the Neuromast package.

Read `edge_result` with `nm_observe`. Its kind is `inferred`. The SenML
reading carries the result and model provenance in a JSON string.
For an unknown reading, use its producer and `nm_describe` to find the
model provenance. Sample grants are observe-only.

Image samples configure purpose, crop, mask and zero retention in advance.
The live camera command keeps frames on the board and in memory.
Vision and speech fixtures are temporary. All samples leave microphones closed.

The PyTorch runtime warned about Orin architecture support. The measured
GPU paths completed on this Jetson. Search and OCR use ONNX Runtime on the CPU.

[All pages](../../docs/llms.txt)
