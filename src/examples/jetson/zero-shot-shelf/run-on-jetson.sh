#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../runtime.sh" "$here"
cd "$src"
# Serialize the model processes on this shared-memory board.
exec flock -n "$root/model.lock" "$venv/bin/python" examples/jetson/benchmark.py \
    "$sample_dir" "$assets" "$root/results/$sample" "$@"
