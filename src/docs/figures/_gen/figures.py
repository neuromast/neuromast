"""The docs figures: each entry pairs its words (message, alt text, caption, pages) with a draw
function that returns a Fig drawn in colour tokens.

The concept and safety figures are in concepts.py, the board wiring figures in wiring.py (one
per sample's wiring.json) and the Jetson pipeline figures in pipelines.py (one per sample's
model.json). The message is the figure's title; the alt text states the same message.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial

import carrier
import concepts
from pipelines import PIPELINES, files
from wiring import BANNER, BOARDS, Sample, voltage
from wiring import draw as draw_wiring


@dataclass(frozen=True)
class Meta:
    name: str
    message: str
    alt: str
    caption: str
    pages: tuple[str, ...]


SYSTEM = Meta(
    "system",
    "The gateway connects the agent to devices under authority the owner holds.",
    "The gateway connects the agent to devices under authority the owner holds: facts flow up "
    "to the agent host, requests flow down to the gateway, the owner approves at an authority "
    "service in its own OS account, and only a write with its signed admission reaches the "
    "board, whose firmware enforces its own limits.",
    "The board action path. The agent holds no device key; the authority service signs one "
    "admission at a time; a Jetson worker sends inferred facts only. Simulated design.",
    ("index.md", "concepts/how-neuromast-works.md"),
)

LIFECYCLE = Meta(
    "request-lifecycle",
    "The gateway, the authority service and the device must all allow an action.",
    "The gateway, the authority service and the device must all allow an action: a sequence "
    "in which the gateway checks the request, the authority service checks, challenges the "
    "board and signs an admission, and the board rechecks the signed write and acts at most "
    "once; any check can refuse with no effect.",
    "One nm_request to a board, in eight messages. Any check can refuse, and the refusal names "
    "the check, bound and enforcer. A stop skips this path. Simulated only.",
    ("concepts/how-neuromast-works.md",),
)

RECOVERY = Meta(
    "request-recovery",
    "A missing write reply means: look the command up before any new write.",
    "A missing write reply means: look the command up before any new write. The gateway reads "
    "the device back by cmd; a recorded outcome settles the receipt, and an unknown command "
    "stays fenced and is never resent.",
    "What the gateway does when a write's reply is lost or it restarts mid-write (device "
    "contract DC-26). Stop still works while the output is fenced. Simulated only.",
    ("guides/recover-from-a-lost-link.md",),
)

LOSS = Meta(
    "loss-and-safe-state",
    "A powered GPIO node ends a pulse or hold on its own clock.",
    "A powered GPIO node ends a pulse or hold on its own clock: three timelines in which a "
    "silent agent, a cut data link and a gateway restart each end with the output off at the "
    "device's deadline, with nothing renewed and nothing recreated.",
    "Positions show order, not measured time; spans are owner and device limits. A "
    "provider-only loss and a qualified instrument run are separate cases. Simulated only.",
    ("safety.md", "guides/recover-from-a-lost-link.md"),
)

WAKE = Meta(
    "wake-path",
    "A wake needs an eligible route with budget; a storm leaves one summary.",
    "A wake needs an eligible route with budget; a storm leaves one summary: a decision flow "
    "from a fired rule, where an ineligible or non-urgent event stays in the ledger, a spent "
    "budget collapses firings into one stored summary with counts, and only an eligible route "
    "with budget reserves and sends a wake note.",
    "The simulated watch. A wake note grants no authority, and a host turn needs its own evidence.",
    ("concepts/attention-and-wakes.md", "tutorials/watch-and-wake.md"),
)

EDGE = Meta(
    "edge-model-pipeline",
    "The raw frame stays on the Jetson; the gateway receives a typed inference.",
    "The raw frame stays on the Jetson; the gateway receives a typed inference: inside the "
    "worker a frame is cropped and masked, a pinned local model runs, and only a typed claim "
    "crosses to the gateway as an inferred fact with digest and grade, with a masked crop "
    "leaving only on request through an expiring handle a grant allows.",
    "The general privacy boundary for an edge model. Each Jetson sample below has its own "
    "view. Simulated design.",
    (
        "tutorials/first-edge-model.md",
        "guides/set-up-the-jetson-camera-worker.md",
        "guides/add-an-edge-model.md",
    ),
)

SAFETY = Meta(
    "safety-four",
    "The LED stop lives in the circuit, the limits in the Pico, approval at the console.",
    "The LED stop lives in the circuit, the limits in the Pico, approval at the console: on "
    "the Pico LED sample, stop contact A opens the LED current without firmware, the Pico "
    "ends each pulse on its own clock and enforces the owner's caps, and the owner approves "
    "a routine's digest at the console; the agent holds no key.",
    "The four safety items on one acting sample, each under the part that enforces it. The "
    "limits are scripted values in the sample, so none is shown. Simulated only.",
    (
        "safety.md",
        "../examples/pico/led-pulse-with-stop/README.md",
        "tutorials/first-pico.md",
    ),
)
# -- board wiring, from each sample's wiring.json -------------------------------------------


def wiring_meta(s: Sample) -> Meta:
    pins = s.pins()
    names = [str(p["pin"]) for p in pins]
    listed = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]
    alt = (
        f"{s.title}: candidate wiring for the {s.path} sample, a schematic of the {s.board}'s "
        f"{len(names)} used pins ({listed}) and their parts."
    )
    if s.stop:
        alt += " " + s.stop
    caption = (
        f"{s.message} {BANNER}. Generated from wiring.json; pins and voltages are scripted "
        "and none has been checked on a board."
    )
    pages = (f"../examples/{s.path}/README.md", *((s.tutorial,) if s.tutorial else ()))
    return Meta(s.name, s.message, alt, caption, pages)


WIRING = tuple((wiring_meta(s), partial(draw_wiring, s)) for s in BOARDS)

CARRIER = Meta(
    carrier.NAME,
    carrier.TITLE + ".",
    carrier.alt(),
    "The PicoBricks pin map on the owner's Pico H, and what the first real board session did "
    "on each pin. Real, 27 November 2026; the soil probe is not reaching GP28 yet.",
    ("status.md",),
)
VOLTAGES = {s.name: sorted({voltage(p) for p in s.pins()}) for s in BOARDS}


# -- Jetson pipelines, from each sample's model.json and scenario.json ----------------------

PIPELINE_WORDS = {  # the message is the figure's title in pipelines.py
    "detect-objects": (
        "Only typed counts for allowed labels leave the Jetson; the frame never does.",
        "counts and confidence for its allowed labels",
    ),
    "zero-shot-shelf": (
        "Every fixed pocket gets a model check and a pixel check; no pixels leave.",
        "a label, score and embedding per pocket beside a pixel check",
    ),
    "local-search": (
        "The Jetson searches the records it is sent; only the top three come back.",
        "the top three matching records",
    ),
}


def pipeline_meta(sample: str) -> Meta:
    model, _ = files(sample)
    message, result = PIPELINE_WORDS[sample]
    alt = (
        f"{message[:-1]}: the {sample} pipeline on the Jetson runs the local model {model['id']} "
        f"({model['licence']}, {model['provenance']}) and sends only {result}, recorded in "
        "the gateway as an inferred fact."
    )
    caption = (
        f"{message} The model is {model['id']} under {model['licence']}. The gate replays "
        "recorded outputs (scripted); no timing is shown."
    )
    return Meta(
        f"pipeline-jetson-{sample}",
        message,
        alt,
        caption,
        (f"../examples/jetson/{sample}/README.md", "tutorials/first-edge-model.md"),
    )


PIPELINE_FIGURES = tuple((pipeline_meta(name), draw) for name, draw in PIPELINES)


FIGURES = (
    (SYSTEM, concepts.system),
    (LIFECYCLE, concepts.request_lifecycle),
    (RECOVERY, concepts.request_recovery),
    (LOSS, concepts.loss_and_safe_state),
    (WAKE, concepts.wake_path),
    (SAFETY, concepts.safety_four),
    (EDGE, concepts.edge_model_pipeline),
    *PIPELINE_FIGURES,
    *WIRING,
    (CARRIER, carrier.draw),
)
