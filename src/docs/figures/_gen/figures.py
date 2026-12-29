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
import edge
from pipelines import CHECKED, PIPELINES, files, flow
from wiring import BANNER, BOARDS, Sample, voltage
from wiring import draw as draw_wiring


@dataclass(frozen=True)
class Meta:
    name: str
    message: str
    alt: str
    caption: str
    pages: tuple[str, ...]


FLEET_SYSTEM = Meta(
    "edge-system",
    edge.SYSTEM + ".",
    "Two sensor boards feed one local model. A Raspberry Pi Zero 2 W turns Pico readings into "
    "a dry index. A Jetson pulls that index over SSH, combines it with ESP32 temperature and "
    "runs a local model for advice.",
    "The Pi and Jetson run separate programs. Only the selected dry index crosses the SSH "
    "link. Scripted example.",
    ("../../README.md", "../README.md"),
)

FLEET_DEPLOY = Meta(
    "edge-deployment",
    edge.DEPLOY + ".",
    "A revision goes live only after a fresh first cycle. The agent plans and checks the "
    "program, the owner approves that revision locally, and deployment tests it before "
    "switching. A failed test leaves the active revision in place.",
    "The owner approves a hardware program before deployment. Rollback also checks the "
    "candidate before switching. Scripted example.",
    ("guides/edge-fleet.md",),
)

FLEET_FRESH = Meta(
    "edge-freshness",
    edge.FRESH + ".",
    "When the Pi link fails, room readings still update. The dry index, advice and model "
    "summary become unknown. ESP32 temperature and humidity and Jetson memory stay available. "
    "History preserves earlier results.",
    "A running site can be degraded while some readings stay fresh. Offline replay skips the "
    "local model. Scripted example.",
    ("guides/edge-fleet.md",),
)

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
    "An ordinary write requires the gateway, authority and board to agree.",
    "An ordinary write requires the gateway, authority and board to agree. The gateway checks "
    "the request. The authority challenges the board and signs an admission. The board "
    "rechecks the signed write and acts at most once. Any check can refuse with no effect. "
    "An authenticated stop needs no admission.",
    "One nm_request to a board, in eight messages. A refusal names the reason, "
    "enforcer and any applicable bound. A stop skips this path. Simulated only.",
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
    "The raw frame stays on the Jetson; the gateway receives a typed inference. The worker "
    "runs a pinned model on a masked crop and sends only the claim with its digest and "
    "grade. A separate tray camera can return a masked crop on request with a valid grant "
    "and an unexpired evidence handle.",
    "The edge worker keeps frames local. Only the separate tray camera offers evidence. "
    "Simulated design.",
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
    "Four safeguards protect the LED circuit. Each card connects to the part that enforces "
    "it. The example uses scripted limits and simulated equipment.",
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
    if s.path == "pico/light-loop":
        return Meta(
            s.name,
            s.message,
            f"{s.message} Candidate Pico connections use {listed}. A separate witness "
            "board observes the LED. Contact B tells the firmware to latch.",
            "Scripted wiring from wiring.json. Check the pins and voltages against your "
            "own board before connecting anything.",
            (f"../examples/{s.path}/README.md",),
        )
    if s.path == "pico/keypad-status-board":
        alt = (
            f"{s.message} Candidate Pico wiring uses {listed}. GP15 enables the SPI isolator "
            "and the light rail's load switch. Its pull-down defaults both to off. The "
            "expander has separate supply and return conductors."
        )
    if s.stop:
        alt += " " + s.stop
    caption = (
        f"{s.message} {BANNER}. Pins and voltages are scripted in wiring.json. "
        "This circuit awaits bench verification."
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
        "The Jetson reports counts and confidence while keeping images local.",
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
    model, scenario = files(sample)
    if sample in CHECKED:
        story = flow(sample, scenario)
        alt = (
            f"{story.message}. The Jetson worker runs {model['id']} locally and sends "
            f"{story.result} to the gateway as an inferred fact. {story.caution[1]}"
        )
        if sample == "camera-check":
            alt = (
                f"{story.message}. This scripted test uses synthetic frames and a simulated "
                f"detector. It reports {story.result} to the gateway. The live worker uses "
                f"{model['id']}."
            )
        return Meta(
            f"pipeline-jetson-{sample}",
            story.message + ".",
            alt,
            f"The live worker uses {model['id']} under {model['licence']}. "
            + (
                "The scripted check uses synthetic frames and a simulated detector."
                if sample == "camera-check"
                else "Scripted replay uses recorded model outputs."
            ),
            (f"../examples/jetson/{sample}/README.md",),
        )
    message, result = PIPELINE_WORDS[sample]
    alt = (
        f"{message[:-1]}: the {sample} pipeline on the Jetson runs the local model {model['id']} "
        f"({model['licence']}, {model['provenance']}) and sends only {result}, recorded in "
        "the gateway as an inferred fact."
    )
    if sample == "detect-objects":
        alt = (
            f"{message} The Jetson runs {model['id']} on the masked crop. The gateway receives "
            f"{result}, or unknown if the crop is unusable."
        )
    caption = (
        f"{message} The model is {model['id']} under {model['licence']}. The gate replays "
        "recorded outputs (scripted); no timing is shown."
    )
    if sample == "detect-objects":
        caption = (
            f"{message} The scripted replay uses recorded outputs from {model['id']} "
            f"under {model['licence']}. No timing is shown."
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
    (FLEET_SYSTEM, edge.system),
    (FLEET_DEPLOY, edge.deployment),
    (FLEET_FRESH, edge.freshness),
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
