# Camera worker

Run the camera worker on recorded test frames and check its route with `neuromast doctor`.

- **Run** from `src/`: `uv run python examples/stories/camera-worker/client.py`.
- **Label:** scripted.
- **Asserts:** `doctor` exits 0 and reads both `tray` and `lens` once. No camera and no Jetson are needed.
- **Guide:** [Set up the Jetson camera worker](../../../docs/guides/set-up-the-jetson-camera-worker.md).

[All pages](../../../docs/llms.txt)
