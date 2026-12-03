"""Install pinned publisher files into one sample's local asset directory."""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

from neuromast.workers.edge.model import Model


def fetch(url: str, path: Path, expected: str | None = None) -> None:
    def matches(file: Path) -> bool:
        if expected is None:
            return file.stat().st_size > 0
        with file.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == expected

    if path.is_file() and matches(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        scratch = Path(tmp.name)
    try:
        subprocess.run(
            [
                "curl",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--retry",
                "3",
                "--connect-timeout",
                "15",
                "--max-time",
                "900",
                "--output",
                str(scratch),
                url,
            ],
            check=True,
        )
        if not matches(scratch):
            raise ValueError(f"invalid download for {path.name}")
        scratch.replace(path)
    finally:
        scratch.unlink(missing_ok=True)


def install(sample: Path, assets: Path, python: str) -> None:
    model = Model.read(sample / "model.json")
    card = model.manifest
    packages: list[str] = card["packages"]
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            python,
            "--index-url",
            "https://pypi.org/simple",
            *packages,
        ],
        check=True,
    )
    for name in card["files"]:
        checksum = card["digest"].removeprefix("sha256:") if name == card["weights"] else None
        fetch(
            card["source"].replace("/tree/", "/resolve/") + f"/{name}",
            assets / "model" / name,
            checksum,
        )


if __name__ == "__main__":
    install(Path(sys.argv[1]), Path(sys.argv[2]), sys.executable)
