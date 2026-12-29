.venv/bin/neuromast fleet --home "$HOME/.neuromast/jetson-local" commission --save --host jetson \
  --model qwen2.5:1.5b 65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b \
  --ollama-port 12434 --managed-ollama /absolute/path/to/ollama REPLACE_EXECUTABLE_SHA256 /absolute/path/to/models
