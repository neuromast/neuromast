"""Summarise the preregistered two-batch canopy pilot."""

import argparse
import csv
import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal, TypedDict
from xml.etree.ElementTree import Element, SubElement, tostring

END_DAY = 10
THRESHOLD = Decimal("30")
PairOutcome = Literal["dense_earlier", "tie", "sparse_earlier", "indeterminate"]


@dataclass(frozen=True)
class Insert:
    batch: str
    pair: str
    position: str
    insert: str
    treatment: str


@dataclass(frozen=True)
class Score:
    cover: Decimal | None
    reason: str = ""


@dataclass(frozen=True)
class Crossing:
    status: str
    observed_day: int | None
    earliest: int | None
    latest: int | None
    last_valid_day: int | None


class Point(TypedDict):
    day: int
    cover_pct: float | None
    reason: str | None


class Curve(TypedDict):
    batch: str
    pair: str
    position: str
    insert: str
    treatment: str
    days: list[Point]


class Report(TypedDict):
    origin: str
    threshold_pct: int
    dense_earlier_pairs: int
    prediction_met: bool
    comparisons: list[dict[str, object]]
    curves: list[Curve]


def rows(path: Path, columns: tuple[str, ...]) -> Iterator[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or Counter(reader.fieldnames) != Counter(columns):
            raise ValueError(f"{path.name}: expected columns {', '.join(columns)}")
        for row in reader:
            if row.keys() != set(columns) or None in row.values():
                raise ValueError(f"{path.name}, line {reader.line_num}: incomplete row")
            yield {column: row[column].strip() for column in columns}


def assigned_pairs(path: Path) -> dict[tuple[str, str], tuple[Insert, Insert]]:
    groups: dict[tuple[str, str], dict[str, Insert]] = {}
    positions: set[tuple[str, str]] = set()
    inserts: set[str] = set()
    for row in rows(path, ("batch", "pair", "position", "insert", "treatment")):
        entry = Insert(**row)
        position = entry.batch, entry.position
        group = groups.setdefault((entry.batch, entry.pair), {})
        if (
            not all(row.values())
            or entry.treatment not in ("dense", "sparse")
            or entry.treatment in group
            or position in positions
            or entry.insert in inserts
        ):
            raise ValueError(f"invalid or repeated assignment at {position}")
        positions.add(position)
        inserts.add(entry.insert)
        group[entry.treatment] = entry
    batches = Counter(batch for batch, _ in groups)
    if len(batches) != 2 or any(count != 2 for count in batches.values()):
        raise ValueError("expected two pairs in each of two batches")
    if any(len(group) != 2 for group in groups.values()):
        raise ValueError("each pair needs one dense and one sparse insert")
    return {key: (group["dense"], group["sparse"]) for key, group in sorted(groups.items())}


def daily_scores(path: Path, inserts: list[Insert]) -> dict[tuple[str, str, int], Score]:
    positions = {(insert.batch, insert.position) for insert in inserts}
    scores: dict[tuple[str, str, int], Score] = {}
    for row in rows(path, ("batch", "position", "day", "cover_pct", "reason")):
        position = row["batch"], row["position"]
        day = int(row["day"])
        key = *position, day
        if position not in positions or not 1 <= day <= END_DAY or key in scores:
            raise ValueError(f"unknown, out-of-range or repeated score at {key}")
        cover = Decimal(row["cover_pct"]) if row["cover_pct"] else None
        reason = row["reason"]
        if cover is not None and (not cover.is_finite() or not 0 <= cover <= 100 or reason):
            raise ValueError(f"invalid cover or reason at {key}")
        if cover is None and not reason:
            raise ValueError(f"missing score needs a reason at {key}")
        scores[key] = Score(cover, reason)
    return scores


def crossing(curve: list[Score]) -> Crossing:
    first_missing: int | None = None
    observed: int | None = None
    last_valid: int | None = None
    for day, score in enumerate(curve, 1):
        if score.cover is None:
            if observed is None and first_missing is None:
                first_missing = day
        else:
            last_valid = day
            if observed is None and score.cover >= THRESHOLD:
                observed = day
    if last_valid is None:
        return Crossing("no_data", None, None, None, None)
    # A later below-threshold score cannot rule out a transient crossing on a missed day.
    if observed is not None:
        return Crossing("crossed", observed, first_missing or observed, observed, last_valid)
    return Crossing("right_censored", None, first_missing or last_valid + 1, None, last_valid)


def comparison(dense: Crossing, sparse: Crossing) -> tuple[PairOutcome, int | None, int | None]:
    if dense.earliest is None or sparse.earliest is None:
        return "indeterminate", None, None
    # These are integer daily slots. A censored crossing has no finite upper bound.
    minimum = sparse.earliest - dense.latest if dense.latest is not None else None
    maximum = sparse.latest - dense.earliest if sparse.latest is not None else None
    if minimum is not None and minimum >= 1:
        return "dense_earlier", minimum, maximum
    if maximum is not None and maximum <= -1:
        return "sparse_earlier", minimum, maximum
    if minimum == maximum == 0:
        return "tie", minimum, maximum
    return "indeterminate", minimum, maximum


def analyse(assignments: Path, scores: Path, origin: str) -> Report:
    pairs = assigned_pairs(assignments)
    scores_by_day = daily_scores(scores, [insert for pair in pairs.values() for insert in pair])
    comparisons: list[dict[str, object]] = []
    curves: list[Curve] = []
    wins = 0
    for (batch, pair), (dense, sparse) in pairs.items():
        crossings: list[Crossing] = []
        for insert in (dense, sparse):
            daily = [
                scores_by_day.get((batch, insert.position, day), Score(None, "no_record"))
                for day in range(1, END_DAY + 1)
            ]
            crossed = crossing(daily)
            crossings.append(crossed)
            curves.append(
                {
                    "batch": batch,
                    "pair": pair,
                    "position": insert.position,
                    "insert": insert.insert,
                    "treatment": insert.treatment,
                    "days": [
                        {
                            "day": day,
                            "cover_pct": float(score.cover) if score.cover is not None else None,
                            "reason": score.reason or None,
                        }
                        for day, score in enumerate(daily, 1)
                    ],
                }
            )
        dense_crossing, sparse_crossing = crossings
        outcome, minimum, maximum = comparison(dense_crossing, sparse_crossing)
        wins += outcome == "dense_earlier"
        comparisons.append(
            {
                "batch": batch,
                "pair": pair,
                "dense": asdict(dense_crossing),
                "sparse": asdict(sparse_crossing),
                "sparse_minus_dense_days": {"min": minimum, "max": maximum},
                "outcome": outcome,
            }
        )
    return {
        "origin": origin,
        "threshold_pct": int(THRESHOLD),
        "dense_earlier_pairs": wins,
        "prediction_met": wins >= 3,
        "comparisons": comparisons,
        "curves": curves,
    }


def plot(report: Report) -> str:
    """Draw one pair per panel. Break both lines at missing daily observations."""
    root = Element(
        "svg",
        {"xmlns": "http://www.w3.org/2000/svg", "viewBox": "0 0 860 570", "role": "img"},
    )
    SubElement(root, "title").text = "Daily canopy cover across all pairs"

    def label(parent: Element, x: int, y: int, text: str, size: int = 13) -> None:
        SubElement(
            parent, "text", x=str(x), y=str(y), fill="#202820", attrib={"font-size": str(size)}
        ).text = text

    SubElement(root, "rect", width="860", height="570", fill="#fff")
    group = SubElement(root, "g", attrib={"font-family": "sans-serif"})
    label(group, 24, 29, f"Daily canopy cover · {report['origin']}", 20)
    label(group, 24, 52, "Green = dense   ·   Blue = sparse   ·   Dashed = 30% threshold")

    curves = report["curves"]
    for index, (dense, sparse) in enumerate(zip(curves[::2], curves[1::2], strict=True)):
        panel = SubElement(
            group, "g", transform=f"translate({30 + (index % 2) * 420} {82 + (index // 2) * 240})"
        )
        label(panel, 0, 0, f"Batch {dense['batch']} · Pair {dense['pair']}", 15)
        SubElement(panel, "path", d="M38 20 V180 H368", fill="none", stroke="#a9ada9")
        SubElement(
            panel,
            "path",
            d="M38 132 H368",
            stroke="#848a84",
            attrib={"stroke-dasharray": "4 4"},
        )
        for day in range(1, END_DAY + 1):
            label(panel, 36 + (day - 1) * 36, 199, str(day))
        for cover, y in ((100, 24), (30, 136), (0, 184)):
            label(panel, 0, y, f"{cover}%")
        label(panel, 170, 220, "Scoring day")
        for curve, color in ((dense, "#237142"), (sparse, "#245a9b")):
            previous: tuple[float, float] | None = None
            for score in curve["days"]:
                cover = score["cover_pct"]
                if cover is None:
                    previous = None
                    continue
                x = 40 + (score["day"] - 1) * 36
                y = 180 - cover * 1.6
                if previous is not None:
                    x0, y0 = previous
                    SubElement(
                        panel, "path", d=f"M{x0} {y0:g} L{x} {y:g}", stroke=color, fill="none"
                    )
                SubElement(panel, "circle", cx=str(x), cy=f"{y:g}", r="3", fill=color)
                previous = x, y
    return tostring(root, encoding="unicode")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assignments", type=Path)
    parser.add_argument("scores", type=Path)
    parser.add_argument(
        "--origin", choices=("scripted", "simulated", "bench-measured"), required=True
    )
    parser.add_argument("--plot", type=Path, help="write a new SVG curve plot")
    args = parser.parse_args()
    try:
        report = analyse(args.assignments, args.scores, args.origin)
        if args.plot:
            with args.plot.open("x", encoding="utf-8") as stream:
                stream.write(plot(report))
    except (OSError, ValueError, InvalidOperation, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
