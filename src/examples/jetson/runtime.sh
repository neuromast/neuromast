#!/usr/bin/env bash
# Sourced only by the sample installers and launchers.
sample_dir=$(cd "$1" && pwd)
sample=$(basename "$sample_dir")
src=$(cd "$sample_dir/../../.." && pwd)
root="$HOME/neuromast-edge/w1"
assets="$root/assets/$sample"
venv="$root/venvs/$sample"
export PATH="$HOME/.local/bin:$PATH"
export UV_CACHE_DIR="$HOME/neuromast-edge/cache/uv" UV_PYTHON_DOWNLOADS=never
export XDG_CACHE_HOME="$root/cache" XDG_CONFIG_HOME="$root/config"
export CUDA_CACHE_PATH="$root/cache/cuda" HF_HOME="$root/cache/huggingface"
export TMPDIR="$root/tmp" PYTHONDONTWRITEBYTECODE=1 TOKENIZERS_PARALLELISM=false
export HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export PYTHONPATH="$src"
