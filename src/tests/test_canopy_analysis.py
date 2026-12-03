"""The scripted pair analysis and its handling of incomplete or inconsistent data."""

import subprocess
import sys
from pathlib import Path

import pytest

from neuromast.adapters.config import Obj, decode

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "plant-bookcase"
ASSIGNMENTS = EXAMPLE / "canopy-assignments-scripted.csv"
SCORES = EXAMPLE / "canopy-scores-scripted.csv"


def run(
    scores: Path, *options: str, check: bool = True, assignments: Path = ASSIGNMENTS
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        (
            sys.executable,
            str(EXAMPLE / "analyze_canopy.py"),
            str(assignments),
            str(scores),
            "--origin",
            "scripted",
            *options,
        ),
        capture_output=True,
        check=check,
    )


def pairs(report: Obj) -> dict[tuple[str, str], Obj]:
    return {(result["batch"], result["pair"]): result for result in report["comparisons"]}


def test_scripted_report_and_curve_gaps(tmp_path: Path) -> None:
    plot = tmp_path / "curves.svg"
    report = decode(run(SCORES, "--plot", str(plot)).stdout)
    by_pair = pairs(report)
    assert report["origin"] == "scripted"
    assert report["dense_earlier_pairs"] == 2 and report["prediction_met"] is False
    assert len(by_pair) == 4 and len(report["curves"]) == 8
    assert by_pair["1", "near"]["sparse_minus_dense_days"] == {"min": 1, "max": 1}
    assert by_pair["1", "far"]["outcome"] == "tie"
    assert by_pair["2", "near"]["sparse_minus_dense_days"] == {"min": -1, "max": 0}
    assert by_pair["2", "near"]["outcome"] == "indeterminate"
    assert by_pair["2", "far"]["sparse"] == {
        "status": "right_censored",
        "observed_day": None,
        "earliest": 11,
        "latest": None,
        "last_valid_day": 10,
    }
    assert by_pair["2", "far"]["sparse_minus_dense_days"] == {"min": 1, "max": None}
    curve = next(curve for curve in report["curves"] if curve["insert"] == "a2")
    assert curve["days"][2] == {"day": 3, "cover_pct": None, "reason": "shifted"}
    svg = plot.read_text()
    assert "scripted" in svg and svg.count("<circle ") == 79
    assert 'd="M76 167.2 L148 130.4"' not in svg  # do not bridge the missing third day


def test_early_censoring_and_all_missing(tmp_path: Path) -> None:
    scores = tmp_path / "short.csv"
    scores.write_text(
        SCORES.read_text().replace("2,canopy_c,10,29,\n", "").replace("1,canopy_a,1,0,\n", "")
    )
    by_pair = pairs(decode(run(scores).stdout))
    assert by_pair["2", "far"]["sparse"] == {
        "status": "right_censored",
        "observed_day": None,
        "earliest": 10,
        "latest": None,
        "last_valid_day": 9,
    }
    assert by_pair["2", "far"]["outcome"] == "indeterminate"
    scores.write_text("batch,position,day,cover_pct,reason\n")
    report = decode(run(scores).stdout)
    assert all(pair["dense"]["status"] == "no_data" for pair in pairs(report).values())
    assert all(pair["outcome"] == "indeterminate" for pair in pairs(report).values())
    assert all(day["reason"] == "no_record" for curve in report["curves"] for day in curve["days"])


def test_opposite_result_is_retained(tmp_path: Path) -> None:
    scores = tmp_path / "opposite.csv"
    scores.write_text(SCORES.read_text().replace("1,canopy_a,2,5,\n", "1,canopy_a,2,30,\n"))
    pair = pairs(decode(run(scores).stdout))["1", "near"]
    assert pair["outcome"] == "sparse_earlier"
    assert pair["sparse_minus_dense_days"] == {"min": -1, "max": -1}


@pytest.mark.parametrize("crossed", [True, False])
def test_earlier_gap_stays_unresolved_after_a_valid_below_threshold_score(
    tmp_path: Path, crossed: bool
) -> None:
    scores = tmp_path / "gap.csv"
    example = SCORES.read_text()
    rows = [
        line for line in example.splitlines() if not line.startswith(("1,canopy_a,", "1,canopy_b,"))
    ]
    rows.extend(
        (
            "1,canopy_a,1,20,",
            "1,canopy_a,2,,missed",
            "1,canopy_a,3,20,",
            "1,canopy_a,4,40," if crossed else "1,canopy_a,4,25,",
            "1,canopy_b,1,20,",
            "1,canopy_b,2,20,",
            "1,canopy_b,3,30,",
        )
    )
    scores.write_text("\n".join(rows) + "\n")
    pair = pairs(decode(run(scores).stdout))["1", "near"]
    assert pair["outcome"] == "indeterminate"
    assert pair["sparse_minus_dense_days"] == {"min": -1, "max": 1 if crossed else None}
    assert pair["sparse"] == {
        "status": "crossed" if crossed else "right_censored",
        "observed_day": 4 if crossed else None,
        "earliest": 2,
        "latest": 4 if crossed else None,
        "last_valid_day": 4,
    }


def test_invalid_scores_and_assignments_are_refused(tmp_path: Path) -> None:
    scores = tmp_path / "duplicate.csv"
    scores.write_text(SCORES.read_text() + "1,canopy_a,1,20,\n")
    result = run(scores, check=False)
    assert result.returncode == 2 and b"repeated score" in result.stderr
    assignments = tmp_path / "assignments.csv"
    assignments.write_text(ASSIGNMENTS.read_text().replace("1,near,canopy_b,b1,dense", ""))
    result = run(SCORES, check=False, assignments=assignments)
    assert result.returncode == 2 and b"one dense and one sparse" in result.stderr
