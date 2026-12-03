#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../runtime.sh" "$here"
cd "$src"
if (( $# )); then
    printf 'Usage: bash examples/jetson/camera-check/run-on-jetson.sh\n' >&2
    exit 2
fi
ulimit -c 0
exec flock -n "$root/model.lock" "$venv/bin/python" "$sample_dir/measure.py" \
    "$assets" "$root/results/$sample"
