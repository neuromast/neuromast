"""Pipeline figures for the Jetson edge-model samples, read from each sample's files.

The model's name, licence and provenance grade come from the sample's model.json; the purpose,
labels and input licence from scenario.json; the local-search query from the edge worker. So a
figure follows those files: when one changes, `build.py --check` reports the figure out of date.
No figure shows a timing, a memory figure or a score.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from kit import Fig, text_width

SRC = Path(__file__).resolve().parents[3]
JETSON = SRC / "examples" / "jetson"
WORKER = SRC / "neuromast" / "workers" / "edge" / "worker.py"

ZX = 24  # the worker zone's left edge
GX, GW = 470, 226  # the gateway column
SCRIPTED = "Scripted: the gate replays recorded outputs. No timing is shown."


def files(sample: str) -> tuple[dict[str, object], dict[str, object]]:
    folder = JETSON / sample
    model = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    scenario = json.loads((folder / "scenario.json").read_text(encoding="utf-8"))
    return model, scenario


def model_lines(model: dict[str, object], width: float) -> list[tuple[str, str]]:
    """The model id in mono, split after the owner's name if it is too wide, then the facts."""
    mid = str(model["id"])
    owner, _, rest = mid.partition("/")
    ids = [mid] if text_width(mid, "tm") <= width - 16 else [owner + "/", rest]
    runtime = model.get("runtime")
    device = ""
    if isinstance(runtime, dict):
        device = "GPU" if str(runtime.get("device", "")).startswith("cuda") else "CPU"
    return [
        ("th", f"Local model ({device})" if device else "Local model"),
        *(("tm", i) for i in ids),
        ("ts", f"{model['licence']} · {model['provenance']}"),
    ]


def strs(value: object) -> list[str]:
    """The strings of a JSON list, or the keys of a JSON object."""
    assert isinstance(value, (list, dict))
    return [str(x) for x in value]


def listing(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def gateway(f: Fig, model: dict[str, object], y: float, gx: float = GX) -> float:
    """The gateway's record of the inferred fact from y, and the agent reading it below;
    returns the bottom."""
    gw = 696 - gx
    f.box(
        gx,
        y,
        gw,
        122,
        "infra",
        [
            ("th", "Gateway"),
            ("tm", "kind: inferred"),
            ("tm", f"grade: {model['provenance']}"),
            ("tm", f"licence: {model['licence']}"),
        ],
        shape="square",
        heavy=True,
    )
    f.arrow([(gx + gw / 2, y + 122), (gx + gw / 2, y + 166)], "sense")
    f.text(gx + gw / 2 + 8, y + 144, "nm_observe", "tm")
    f.box(gx, y + 168, gw, 52, "agent", [("th", "Agent reads it")], shape="capsule")
    return y + 220


def crossing(
    f: Fig, x0: float, zone: float, y: float, words: tuple[str, ...], gx: float = GX
) -> None:
    """The one arrow that crosses the worker boundary, labelled outside the zone."""
    f.arrow([(x0, y), (gx - 2, y)], "sense")
    for i, w in enumerate(reversed(words)):
        f.text((zone + gx) / 2, y - 14 - 18 * i, w, "tc", "middle", fg="te-t")


def never(f: Fig, y: float, what: str) -> None:
    f.text(ZX + 16, y, "Never leaves the worker:", "tc", fg="co-t")
    f.text(ZX + 16, y + 20, what, "tn")


def detect_objects() -> Fig:
    model, scen = files("detect-objects")
    labels = strs(scen["labels"])
    public = scen["public_input"]
    assert isinstance(public, dict)
    title = "Only typed counts for allowed labels leave the Jetson; the frame never does"
    f = Fig(
        "pipeline-jetson-detect-objects",
        title,
        "A boundary pipeline inside the Jetson worker, which has no outputs. Its input is a "
        f"still public test photo ({public['licence']}); no camera is attached. The worker "
        "crops the frame to the owner's rectangle and masks it. A dark, flat or covered crop "
        "gives unknown, not a count. Otherwise only the masked crop reaches the local model, "
        f"{model['id']}, licence {model['licence']}, provenance grade {model['provenance']}, "
        "pinned by its sha256 digest. The worker keeps detections for the allowed labels only "
        f"({listing(labels)}) and reports a count and the highest confidence for each. Only "
        "those typed counts cross to the gateway, which records an inferred fact with the "
        "model's grade and licence; the agent reads it with nm_observe. The frame, the crop "
        "and the pixels never leave the worker: they stay in memory and retention is zero. "
        "The gate replays recorded outputs (scripted); no timing is shown.",
    )
    y = f.headline(title)
    f.text(24, y, f"Scripted replay · input: a public test still, {public['licence']}", "tr")
    f.zone(ZX, 96, 296, 470, "Jetson worker · memory only")
    x0, w = 44, 256
    cx = x0 + w / 2
    f.box(
        x0,
        128,
        w,
        52,
        "infra",
        [("th", "Public test still"), ("ts", "no camera attached")],
        shape="clip",
    )
    f.arrow([(cx, 180), (cx, 214)], "sense")
    f.box(x0, 216, w, 52, "infra", [("th", "Crop and mask"), ("ts", "the owner's rectangle")])
    f.arrow([(x0 + w, 242), (346, 242)])
    f.text(352, 242, "unknown", "tc")
    f.text(352, 262, "if the crop is unusable", "tr")
    f.arrow([(cx, 268), (cx, 302)], "sense")
    lines = model_lines(model, w)
    mh = 20 * len(lines) + 22
    f.box(x0, 304, w, mh, "infra", lines)
    y2 = 304 + mh
    f.arrow([(cx, y2), (cx, y2 + 34)], "sense")
    f.box(
        x0,
        y2 + 36,
        w,
        72,
        "sense",
        [("th", "Allowed labels only"), ("ts", listing(labels)), ("ts", "count + top confidence")],
        heavy=True,
    )
    yc = y2 + 72
    crossing(f, x0 + w, 320, yc, ("counts and", "confidence"))
    gateway(f, model, yc - 40)
    never(f, 526, "the frame, the crop, the pixels")
    f.text(24, 600, SCRIPTED, "tn")
    f.text(24, 620, "The model is pinned by its sha256 digest in model.json.", "tr")
    return f


def zero_shot_shelf() -> Fig:
    model, scen = files("zero-shot-shelf")
    regions = strs(scen["regions"])
    public = scen["public_input"]
    assert isinstance(public, dict)
    title = "Every fixed pocket gets a model check and a pixel check; no pixels leave"
    f = Fig(
        "pipeline-jetson-zero-shot-shelf",
        title,
        "A fork-and-join pipeline inside the Jetson worker, which has no outputs. Its input is "
        f"a scripted tray still ({public['licence']}). The worker crops and masks it, then "
        f"splits it into the owner's fixed pockets ({listing(regions)}). For each pocket, two "
        f"checks run side by side: the local model, {model['id']}, licence "
        f"{model['licence']}, provenance grade {model['provenance']}, pinned by its sha256 "
        "digest, gives a label, a score and an embedding; a pixel check compares the pocket "
        "with a scripted empty reference. The results join per pocket and cross to the gateway "
        "as an advisory inferred fact; the agent reads it with nm_observe. The frame, the crop "
        "and the pixels never leave the worker. The gate replays recorded outputs (scripted); "
        "no timing or score is shown.",
    )
    y = f.headline(title)
    f.text(24, y, f"Scripted replay · input: a scripted tray still, {public['licence']}", "tr")
    f.zone(ZX, 96, 392, 470, "Jetson worker · memory only")
    x0, x1 = 40, 400
    cx = (x0 + x1) / 2
    f.box(x0, 128, x1 - x0, 48, "infra", [("th", "Scripted tray still")], shape="clip")
    f.arrow([(cx, 176), (cx, 206)], "sense")
    f.box(
        x0,
        208,
        x1 - x0,
        52,
        "infra",
        [("th", "Crop and mask"), ("ts", f"fixed pockets: {listing(regions)}")],
    )
    mw = 220
    lines = model_lines(model, mw)
    mh = 20 * len(lines) + 22
    f.arrow([(x0 + mw / 2, 260), (x0 + mw / 2, 300)], "sense")
    f.arrow(
        [
            (x0 + mw + 12 + (x1 - x0 - mw - 12) / 2, 260),
            (x0 + mw + 12 + (x1 - x0 - mw - 12) / 2, 300),
        ],
        "sense",
    )
    f.text(cx, 280, "each pocket", "tn", "middle")
    f.box(x0, 302, mw, mh, "infra", lines)
    f.box(
        x0 + mw + 12,
        302,
        x1 - x0 - mw - 12,
        mh,
        "infra",
        [("th", "Pixel check"), ("ts", "against a"), ("ts", "scripted"), ("ts", "empty reference")],
    )
    y2 = 302 + mh
    f.arrow([(x0 + mw / 2, y2), (x0 + mw / 2, y2 + 34)], "sense")
    f.arrow(
        [
            (x0 + mw + 12 + (x1 - x0 - mw - 12) / 2, y2),
            (x0 + mw + 12 + (x1 - x0 - mw - 12) / 2, y2 + 34),
        ],
        "sense",
    )
    f.box(
        x0,
        y2 + 36,
        x1 - x0,
        52,
        "sense",
        [("th", "Per pocket, advisory"), ("ts", "label, score, embedding, pixel result")],
        heavy=True,
    )
    yc = y2 + 62
    crossing(f, x1, 416, yc, ("advisory", "result"), gx=490)
    gateway(f, model, yc - 40, gx=490)
    never(f, 526, "the frame, the crop, the pixels")
    f.text(24, 600, SCRIPTED, "tn")
    f.text(24, 620, "The model is pinned by its sha256 digest in model.json.", "tr")
    return f


def query() -> str:
    found = re.search(r'^QUERY = "([^"]+)"', WORKER.read_text(encoding="utf-8"), re.M)
    return found.group(1) if found else ""


def local_search() -> Fig:
    model, _ = files("local-search")
    q = query()
    title = "The Jetson searches the records it is sent; only the top three come back"
    f = Fig(
        "pipeline-jetson-local-search",
        title,
        "A request and return across the Jetson worker's boundary. The gateway sends a "
        "question, such as: " + q + "?, with the facts and notes an observe-only grant can "
        "see, each with its record ID. Inside the worker, which has no outputs, the local text "
        f"model, {model['id']}, licence {model['licence']}, provenance grade "
        f"{model['provenance']}, pinned by its sha256 digest, runs on the CPU, embeds the "
        "records and the question, and holds the index in memory only. A cosine ranking picks "
        "the top three records, and only those come back: record ID, kind, text and score, "
        "recorded as an inferred fact that the agent reads with nm_observe. The vectors and the "
        "index never leave the worker. Use the timestamps in the returned records to answer a "
        "time question. The gate replays recorded outputs (scripted); no timing or score is "
        "shown.",
    )
    y = f.headline(title)
    f.text(24, y, "Scripted replay · input: the gateway's own facts and notes", "tr")
    f.zone(ZX, 96, 296, 400, "Jetson worker · memory only")
    x0, w = 44, 256
    cx = x0 + w / 2
    lines = model_lines(model, w)
    lines = [("th", "Embed and index"), *lines[1:], ("ts", "index held in memory")]
    mh = 20 * len(lines) + 22
    f.box(x0, 136, w, mh, "infra", lines)
    y2 = 136 + mh
    f.arrow([(cx, y2), (cx, y2 + 34)], "sense")
    f.box(
        x0,
        y2 + 36,
        w,
        56,
        "sense",
        [("th", "Cosine rank"), ("ts", "keep the top three")],
        heavy=True,
    )
    # one gateway: a request in, the top three out
    yin = 136 + mh / 2
    yout = y2 + 64
    f.box(
        GX,
        yin - 50,
        GW,
        yout - yin + 100,
        "infra",
        [
            ("th", "Gateway"),
            ("ts", "observe-scoped records"),
            ("tm", "kind: inferred"),
            ("tm", f"grade: {model['provenance']}"),
            ("tm", f"licence: {model['licence']}"),
        ],
        shape="square",
        heavy=True,
    )
    f.arrow([(GX - 2, yin), (x0 + w + 2, yin)], dash=True)
    f.text((320 + GX) / 2, yin - 32, "question +", "tn", "middle")
    f.text((320 + GX) / 2, yin - 14, "scoped records", "tn", "middle")
    crossing(f, x0 + w, 320, yout, ("top three:", "id, kind, text"))
    gb = yout + 50
    f.arrow([(GX + GW / 2, gb), (GX + GW / 2, gb + 44)], "sense")
    f.text(GX + GW / 2 + 8, gb + 22, "nm_observe", "tm")
    f.box(GX, gb + 46, GW, 52, "agent", [("th", "Agent reads it")], shape="capsule")
    never(f, 456, "the vectors and the index")
    f.text(24, 530, SCRIPTED, "tn")
    f.text(24, 550, "Use the returned records' timestamps to answer a time question.", "tr")
    return f


PIPELINES = (
    ("detect-objects", detect_objects),
    ("zero-shot-shelf", zero_shot_shelf),
    ("local-search", local_search),
)
