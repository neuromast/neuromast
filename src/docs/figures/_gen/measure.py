"""Optional independent check of the SVG text boxes rendered by the local Inkscape CLI."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from figures import FIGURES
from kit import THEMES, Fig, Rect


def check_rendered(files: dict[str, str]) -> list[str]:
    """Use actual glyph bounds for the same collision checks as the portable estimates."""
    renderer = shutil.which("inkscape")
    if not renderer:
        return ["--measure requires Inkscape on PATH"]
    figures: dict[str, Fig] = {}
    with TemporaryDirectory() as tmp:
        paths: list[Path] = []
        for meta, draw in FIGURES:
            for face in (*THEMES, "fallback"):
                name = f"{meta.name}-{face}"
                if face == "fallback":
                    # Wider Linux sans-serif where installed. Theme geometry is identical.
                    source = re.sub(
                        'font-family="[^"]+"',
                        'font-family="DejaVu Sans, sans-serif"',
                        files[f"{meta.name}-light.svg"],
                        count=1,
                    )
                else:
                    source = files[name + ".svg"]
                # Stable query keys for text elements. Keep generated SVGs unchanged.
                fig = figures[name] = draw()
                fig.height = fig.canvas_height()
                ids = iter(f"{name}-{i}" for i in range(len(fig.texts)))
                svg = re.sub(r"<text ", lambda _, keys=ids: f'<text id="{next(keys)}" ', source)
                path = Path(tmp) / f"{name}.svg"
                path.write_text(svg, encoding="utf-8")
                paths.append(path)
        try:
            result = subprocess.run(
                [renderer, "--query-all", *paths],
                env={**os.environ, "XDG_CONFIG_HOME": tmp, "LC_NUMERIC": "C"},
                capture_output=True,
                text=True,
                timeout=60,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return [f"Inkscape could not measure the figures ({type(error).__name__})"]

    bounds: dict[str, Rect] = {}
    for row in result.stdout.splitlines():
        key, *values = row.split(",")
        if key.rpartition("-")[0] in figures:
            x, y, w, h = map(float, values)
            bounds[key] = x, y, x + w, y + h
    faults: list[str] = []
    for name, fig in figures.items():
        for index, label in enumerate(fig.texts):
            key = f"{name}-{index}"
            if key not in bounds:
                faults.append(f'{name}: missing rendered text "{label.text}"')
            else:
                label.rect = bounds[key]
        faults.extend(f"{name} (rendered): {problem}" for problem in fig.problems())
    return faults
