"""Run the camera worker on recorded frames, and check its stdio route with `neuromast doctor`.

The frames are 8 by 6 grey test images written here, so this needs no camera and no Jetson.
"""

import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent


def pgm(width: int, height: int, level: int) -> bytes:
    """An 8-bit binary greyscale image of one level."""
    return f"P5\n{width} {height}\n255\n".encode() + bytes([level]) * (width * height)


def main(folder: Path) -> None:
    for name in ("camera.json", "calibration.json"):
        shutil.copy(HERE / name, folder / name)
    (folder / "empty.pgm").write_bytes(pgm(8, 6, 100))  # the owner's empty-tray reference
    (folder / "frames").mkdir()
    (folder / "frames" / "0001.pgm").write_bytes(pgm(8, 6, 100))
    worker = shlex.join([sys.executable, "-m", "neuromast.workers.camera", "--config"])
    target = f"stdio:{worker} {shlex.quote(str(folder / 'camera.json'))}"
    doctor = [sys.executable, "-m", "neuromast.cli", "doctor", "--target", target]
    done = subprocess.run(
        [*doctor, "--read-ref", "tray", "--read-ref", "lens"],
        capture_output=True,
        text=True,
        check=False,
    )
    print(done.stdout, end="")
    assert done.returncode == 0, done.stderr
    assert "PASS  route/read  Each of 2 requested refs appears once." in done.stdout


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        main(Path(scratch))
