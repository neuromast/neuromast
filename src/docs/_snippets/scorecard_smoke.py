"""Exercise the simulated scorecard with a scripted agent and clock."""

from pathlib import Path
from tempfile import TemporaryDirectory

import anyio

from evals.onboarding.__main__ import main
from tests.evals.test_onboarding import trial


def smoke(directory: Path) -> None:
    sealed, run = anyio.run(trial, directory, 100)
    args = [
        "score",
        "--sealed",
        str(sealed),
        "--trace",
        str(run / "trace.jsonl"),
        "--report",
        str(run / "report.json"),
        "--assists",
        "0",
        "--clarity",
        str(run / "c.json"),
        "--out",
        str(run / "score.json"),
    ]
    assert main(args) == 0
    assert main(["table", str(run)]) == 0


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        smoke(Path(directory))
