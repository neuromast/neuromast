"""Pipeline figures for the Jetson edge-model samples, read from each sample's files.

The model's name, licence and provenance grade come from the sample's model.json; the purpose,
labels and input licence from scenario.json; the local-search query from the edge worker. So a
figure follows those files: when one changes, `build.py --check` reports the figure out of date.
No figure shows a timing, a memory figure or a score.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import cast

from kit import Fig, text_width

SRC = Path(__file__).resolve().parents[3]
JETSON = SRC / "examples" / "jetson"
WORKER = SRC / "neuromast" / "workers" / "edge" / "worker.py"

ZX = 24  # the worker zone's left edge
GX, GW = 470, 226  # the gateway column
SCRIPTED = "Scripted replay of recorded outputs. No timing is shown."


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
        name = cast(dict[str, object], runtime).get("device", "")
        device = "GPU" if str(name).startswith("cuda") else "CPU"
    return [
        ("th", f"Local model ({device})" if device else "Local model"),
        *(("tm", i) for i in ids),
        ("ts", f"{model['licence']} · {model['provenance']}"),
    ]


def strs(value: object) -> list[str]:
    """The strings of a JSON list, or the keys of a JSON object."""
    assert isinstance(value, (list, dict))
    return [str(x) for x in cast(list[object] | dict[str, object], value)]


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
    title = "The Jetson reports counts and confidence while keeping images local"
    f = Fig(
        "pipeline-jetson-detect-objects",
        title,
        "The Jetson worker offers no actuator control. Its input is a "
        f"still public test photo ({public['licence']}); no camera is attached. The worker "
        "crops the frame to the owner's rectangle and masks it. If that crop is dark, flat "
        "or covered, only the blind status goes to the gateway. Otherwise the worker passes "
        "the masked crop to the local model, "
        f"{model['id']}, licence {model['licence']}, provenance grade {model['provenance']}, "
        "pinned by its sha256 digest. The worker keeps detections for the allowed labels only "
        f"({listing(labels)}) and reports a count and the highest confidence for each. "
        "The gateway records these as an inferred fact with the model's grade and licence. "
        "The agent reads it with nm_observe. The frame, the crop "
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
    f.arrow([(cx, 180), (cx, 204)], "sense")
    f.box(
        x0,
        206,
        w,
        72,
        "infra",
        [
            ("th", "Crop and mask"),
            ("ts", "Use the owner's rectangle."),
            ("ts", "Unusable crop? Report blind."),
        ],
    )
    f.arrow([(x0 + w, 242), (GX - 2, 242)], "act")
    f.text((320 + GX) / 2, 226, "Blind status only", "tc", "middle", fg="co-t")
    f.box(
        GX,
        208,
        GW,
        68,
        "act",
        [("th", "Gateway"), ("tm", "unknown (blind)")],
        shape="square",
        dash=True,
    )
    f.arrow([(cx, 278), (cx, 302)], "sense")
    f.text(cx + 10, 291, "Usable", "tc", fg="te-t")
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
        "index never leave the worker. The gateway exporter adds a timestamp to the text of "
        "each record. The gate replays recorded outputs (scripted). No timing or score is "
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
    crossing(f, x0 + w, 320, yout, ("ID, kind, text", "and score"))
    gb = yout + 50
    f.arrow([(GX + GW / 2, gb), (GX + GW / 2, gb + 44)], "sense")
    f.text(GX + GW / 2 + 8, gb + 22, "nm_observe", "tm")
    f.box(GX, gb + 46, GW, 52, "agent", [("th", "Agent reads it")], shape="capsule")
    never(f, 456, "the vectors and the index")
    f.text(24, 530, SCRIPTED, "tn")
    f.text(24, 550, "The gateway adds timestamps to record text. Scores rank relevance.", "tn")
    return f


# Four more samples use the same path from one input through a pinned model and a
# per-task output check. The words below describe live operation. The label on each
# figure distinguishes synthetic camera data from replay of the other model outputs.
@dataclass(frozen=True)
class Flow:
    message: str
    result: str
    source: str
    preparation: str
    output: str
    check: str
    private: str
    caution: tuple[str, str]


def flow(sample: str, scenario: dict[str, object]) -> Flow:
    if sample == "camera-check":
        labels = listing(strs(scenario["labels"]))
        return Flow(
            "The camera worker discards frames after use",
            "label counts and timing data",
            "Synthetic frames",
            "Crop and mask in memory",
            "Count allowed labels",
            labels,
            "Frames, crops and embeddings",
            ("The test uses synthetic frames.", "The detector is simulated."),
        )
    if sample == "read-a-label":
        regions = listing(strs(scenario["regions"]))
        return Flow(
            "The worker withholds low-confidence text from the agent",
            "each region's status, confidence and any accepted text",
            "Generated label card",
            f"Crop the {regions} regions",
            "Check each token",
            "Omit text below the threshold",
            "Card pixels and rejected text",
            ("The score stays with the result.", "Treat accepted text as untrusted."),
        )
    if sample == "voice-note":
        public = scenario["public_input"]
        assert isinstance(public, dict)
        return Flow(
            "A transcript keeps its place in the recording",
            "the transcript and each segment's start and end",
            "Public speech clip",
            str(cast(dict[str, object], public)["licence"]),
            "Check segment order",
            "Keep text and clip timestamps",
            "The audio waveform",
            ("The worker verifies the clip digest.", "It never opens a microphone."),
        )
    if sample == "summarise-facts":
        facts = scenario["facts"]
        assert isinstance(facts, list)
        refs = listing([str(fact["ref"]) for fact in cast(list[dict[str, object]], facts)])
        return Flow(
            "A summary carries the facts it used",
            "two sentences with the source facts",
            "Typed facts",
            f"Check the {refs} records",
            "Two complete sentences",
            f"Include source facts for {refs}",
            "The model's internal token IDs",
            ("Compare the text to its sources.", "A summary cannot trigger an action."),
        )
    raise ValueError(f"missing pipeline description for {sample}")


def checked_pipeline(sample: str) -> Fig:
    model, scenario = files(sample)
    story = flow(sample, scenario)
    camera = sample == "camera-check"
    execution = (
        f"The camera test simulates the detector. The live Jetson model is {model['id']}"
        if camera
        else f"The Jetson runs {model['id']} locally"
    )
    f = Fig(
        f"pipeline-jetson-{sample}",
        story.message,
        f"{story.source}. {story.preparation}. {execution} "
        f"({model['licence']}, {model['provenance']}). {story.output}. {story.check}. "
        f"The gateway receives {story.result} as an inferred fact. The agent reads it "
        f"through nm_observe. The worker keeps {story.private.lower()} local. "
        f"{' '.join(story.caution)} "
        "This diagram describes a scripted example and shows no measured performance.",
    )
    y = f.headline(story.message)
    mode = "Scripted camera test" if camera else "Scripted replay"
    f.text(24, y, f"{mode} · No timing values shown", "tn")
    top = y + 28
    f.zone(ZX, top, 312, 390, "Jetson worker")
    x, w, cx = 42, 276, 180
    f.box(
        x,
        top + 38,
        w,
        64,
        "infra",
        [("th", story.source), ("ts", story.preparation)],
        shape="clip",
    )
    f.arrow([(cx, top + 103), (cx, top + 130)], "sense")
    lines = model_lines(model, w)
    if camera:
        lines = [
            ("th", "Simulated detector"),
            ("tm", f"Live pin · {model['id']}"),
            lines[-1],
        ]
    f.box(x, top + 132, w, 86, "infra", lines)
    f.arrow([(cx, top + 219), (cx, top + 246)], "sense")
    f.box(x, top + 248, w, 68, "sense", [("th", story.output), ("ts", story.check)])
    never(f, top + 345, story.private)
    payload = ("summary", "+ sources") if sample == "summarise-facts" else ("inferred", "fact")
    crossing(f, x + w, 336, top + 282, payload, gx=438)
    gateway(f, model, top + 221, gx=438)
    f.text(376, top + 48, "What to check", "th")
    for i, line in enumerate(story.caution):
        f.text(376, top + 78 + 22 * i, line, "tn")
    f.text(376, top + 151, "Model pin", "th")
    f.text(376, top + 181, "Verify the digest in model.json.", "tn")
    return f


CHECKED = ("camera-check", "read-a-label", "voice-note", "summarise-facts")


PIPELINES = (
    ("detect-objects", detect_objects),
    ("zero-shot-shelf", zero_shot_shelf),
    ("local-search", local_search),
    *((sample, partial(checked_pipeline, sample)) for sample in CHECKED),
)
