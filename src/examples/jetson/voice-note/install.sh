#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../runtime.sh" "$here"
mkdir -p "$assets" "$TMPDIR" "$CUDA_CACHE_PATH"
cd "$src"
UV_PROJECT_ENVIRONMENT="$venv" uv sync --locked --no-dev --python /usr/bin/python3.12
"$venv/bin/python" examples/jetson/install.py "$sample_dir" "$assets"
