out="$(mktemp -d)/pico-bundle"
port=/dev/cu.usbmodem-example
uv run python -m firmware.pico.deploy picobricks-read-reduced "$out" --port "$port"
test -f "$out/main.py"
uv run python - "$out/manifest.json" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert not manifest.get("actions"), "the plant bundle must be read-only"
PY
