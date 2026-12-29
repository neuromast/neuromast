"""The concept and safety figures, drawn to the house visual language.

Shapes carry the role: a capsule is the agent or its host, a square box the gateway, a double
outline the authority service, a clipped corner a device or worker, a person glyph the owner
and a diamond a decision. Lines carry the kind of traffic: thin solid teal for facts and
read-backs, dashed neutral for requests, rose for the owner's approval and the signed admission,
and heavy coral for a write that carries a signed admission. Each title states the message.

Words follow design/v0.5/OVERVIEW.md, the specification, the device contract and
src/docs/safety.md. No figure shows a measured number: positions in time are qualitative.
"""

from __future__ import annotations

from kit import Fig

SIM_DESIGN = "Simulated design: no board has run it."
KEY = "Solid teal: facts · dashed: requests · rose: approval · heavy coral: signed write"


def scope(f: Fig, y: float, s: str) -> None:
    f.text(24, y, s, "tr")


def notes(f: Fig, y: float, lines: tuple[str, ...], style: str = "tn") -> float:
    for i, ln in enumerate(lines):
        f.text(24, y + 20 * i, ln, style)
    return y + 20 * len(lines)


# -- system ---------------------------------------------------------------------------------


def system() -> Fig:
    title = "The gateway connects the agent to devices under authority the owner holds"
    f = Fig(
        "system",
        title,
        "A layered view of the board action path. At the top, the agent host, which asks and "
        "reads and holds no device key, and the owner. In the middle, the gateway, which checks "
        "every request and holds only the link key; beside it, inside its own operating-system "
        "account, the authority service, which holds the device keys. Facts and nm.note flow "
        "up from the gateway to the agent; MCP requests flow down. The owner approves locally "
        "at the authority service. The gateway asks the authority service for an admission and "
        "gets back a signed admission. At the bottom, devices that speak the device contract: "
        "Pico or ESP32 firmware, which enforces its own limits, receives a write with the "
        "signed admission and sends readings back; a Jetson camera worker sends inferred facts "
        "only and cannot control actuators. Instrument adapters join the same way. Each "
        "instrument's own controller enforces its limits. Simulated design.",
    )
    y = f.headline(title)
    scope(f, y, SIM_DESIGN + " Shown: the action path to a board.")
    # top row: agent host and owner
    f.box(
        40,
        104,
        320,
        56,
        "agent",
        [("th", "Agent host"), ("ts", "asks and reads; no device key")],
        shape="capsule",
    )
    f.person(664, 106)
    f.text(636, 118, "Owner", "th", "end")
    f.text(636, 138, "sets limits", "ts", "end")
    # agent <-> gateway
    f.arrow([(110, 236), (110, 162)], "sense")
    f.text(118, 199, "facts, nm.note", "tn")
    f.arrow([(300, 162), (300, 234)], dash=True)
    f.text(308, 199, "MCP request", "tn")
    # gateway and the authority service
    f.box(
        40,
        236,
        320,
        64,
        "infra",
        [("th", "Gateway"), ("ts", "checks every request; link key only")],
        shape="square",
    )
    f.zone(500, 212, 196, 110, "Own OS account")
    f.box(
        512,
        244,
        172,
        64,
        "out",
        [("th", "Authority service"), ("ts", "device keys; signs")],
        shape="double",
    )
    f.arrow([(664, 150), (664, 242)], "out")
    f.text(654, 184, "approves locally", "tn", "end")
    f.arrow([(360, 258), (510, 258)], dash=True)
    f.text(436, 246, "asks", "tn", "middle")
    f.arrow([(512, 290), (362, 290)], "out")
    f.text(436, 306, "signed admission", "tn", "middle")
    # devices
    f.arrow([(90, 300), (90, 390)], "act", heavy=True)
    f.text(102, 330, "write + signed", "tc", fg="co-t")
    f.text(102, 350, "admission", "tc", fg="co-t")
    f.arrow([(250, 392), (250, 302)], "sense")
    f.text(258, 340, "readings", "tn")
    f.arrow([(345, 392), (345, 302)], "sense")
    f.text(353, 340, "inferred facts only", "tn")
    f.zone(24, 368, 672, 120)
    f.box(
        40,
        392,
        248,
        62,
        "infra",
        [("th", "Pico or ESP32 firmware"), ("ts", "enforces its own limits")],
        shape="clip",
    )
    f.box(
        330,
        392,
        232,
        62,
        "infra",
        [("th", "Jetson camera worker"), ("ts", "no actuator control")],
        shape="clip",
    )
    f.text(36, 472, "Writes and stops apply to boards with actuator profiles.", "tz")
    notes(
        f,
        512,
        (
            "Instrument adapters join the same way. The instrument's own controller",
            "enforces its limits.",
        ),
    )
    f.text(24, 560, KEY, "tr")
    return f


# -- request lifecycle ------------------------------------------------------------------------

LANES = (90, 270, 450, 625)


def request_lifecycle() -> Fig:
    title = "An ordinary write requires the gateway, authority and board to agree"
    f = Fig(
        "request-lifecycle",
        title,
        "A sequence with four lifelines, time running down: agent, gateway, authority service "
        "and board firmware. 1. The agent sends nm_request to the gateway, which checks it. "
        "2. The gateway asks the authority service for an admission; the authority service "
        "checks its own records. 3. The authority service sends a challenge to the board, "
        "relayed by the gateway's driver. 4. The board returns a device proof. The authority "
        "service verifies it and signs. 5. The authority service returns the signed admission "
        "to the gateway. 6. The gateway sends the write with the signed admission to the board, "
        "which rechecks it and acts at most once. 7. The board returns the outcome. 8. The "
        "gateway returns a receipt to the agent. A refusal ends the request "
        "with no effect. It names the reason, enforcer and any applicable bound. A stop "
        "skips this path: an authenticated stop needs no admission. A lost reply after the "
        "write goes to recovery. Simulated only.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated Pico or ESP32 write · An authenticated stop needs no admission.")
    top, end = 100, 606
    f.box(30, top, 120, 50, "agent", [("th", "Agent")], shape="capsule")
    f.box(210, top, 120, 50, "infra", [("th", "Gateway")], shape="square")
    f.box(375, top, 150, 50, "out", [("th", "Authority"), ("ts", "service")], shape="double")
    f.box(560, top, 130, 50, "infra", [("th", "Board"), ("ts", "firmware")], shape="clip")
    a, g, au, b = LANES
    for x in (a, g, b):
        f.line(x, top + 50, x, end, "zone", dash=True)
    # Leave space for the two gateway-to-board labels across the authority lane.
    for start, finish in ((top + 50, 460), (486, 526), (552, end)):
        f.line(au, start, au, finish, "zone", dash=True)

    def msg(y: float, x0: float, x1: float, label: str, **kw: object) -> None:
        d = 6 if x1 > x0 else -6
        f.arrow([(x0 + d, y), (x1 - d, y)], **kw)  # type: ignore[arg-type]
        f.text((x0 + x1) / 2, y - 12, label, "tc" if kw.get("heavy") else "tn", "middle")

    def check(x: float, y: float, label: str, side: str = "right") -> None:
        f.mark(x, y, "diamond", "co-l")
        if side == "right":
            f.text(x + 12, y, label, "tn")
        else:
            f.text(x - 12, y, label, "tn", "end")

    msg(196, a, g, "1 nm_request", dash=True)
    check(g, 220, "checks")
    msg(262, g, au, "2 asks for admission", dash=True)
    check(au, 286, "checks")
    msg(328, au, b, "3 challenge, via driver", dash=True)
    msg(374, b, au, "4 device proof", dash=True)
    check(au, 398, "verifies, signs")
    msg(440, au, g, "5 signed admission", tone="out")
    msg(486, g, b, "6 write + signed admission", tone="act", heavy=True)
    check(b, 510, "acts at most once", "left")
    msg(552, b, g, "7 outcome", tone="sense")
    msg(594, g, a, "8 receipt")
    f.mark(36, 640, "diamond", "co-l")
    f.text(52, 640, "A refusal names the reason, enforcer and any applicable bound.", "tn")
    notes(
        f,
        660,
        (
            "After step 6 the board rechecks the admission before it can act.",
            "No reply after step 6? The gateway looks the command up first.",
        ),
    )
    return f


# -- request recovery -------------------------------------------------------------------------


def request_recovery() -> Fig:
    title = "A missing write reply means: look the command up before any new write"
    f = Fig(
        "request-recovery",
        title,
        "A state diagram for an uncertain write. The gateway journals the command, cmd, before "
        "it sends the write. If the reply is lost, or the gateway restarts mid-write, the "
        "outcome is uncertain, and the gateway allows no new write or admission for that "
        "output. It reads the device back by cmd. If the device has a record, the receipt "
        "settles with the recorded outcome. If not, the command stays unknown: it is fenced and "
        "never resent or readmitted. Stop still works while the output is fenced. A lost "
        "renewal reply is checked with health and leases[] instead. Simulated only.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated · after step 6 of the request sequence · device contract DC-26")
    f.box(
        200,
        104,
        320,
        56,
        "infra",
        [("th", "Write sent"), ("ts", "the gateway journalled its cmd first")],
    )
    f.arrow([(360, 160), (360, 220)])
    f.text(372, 190, "reply lost, or restart mid-write", "tc", fg="co-t")
    f.box(
        200,
        222,
        320,
        56,
        "act",
        [("th", "Outcome uncertain"), ("ts", "no new write or admission here")],
    )
    f.arrow([(360, 278), (360, 334)], "sense")
    f.text(372, 306, "read back by cmd", "tn")
    f.diamond(360, 384, 230, 96, ["Device has a", "record of cmd?"])
    f.arrow([(245, 384), (160, 384), (160, 462)], "sense")
    f.text(202, 372, "yes", "tc", "middle")
    f.arrow([(475, 384), (560, 384), (560, 462)])
    f.text(518, 372, "no", "tc", "middle")
    f.box(
        40,
        464,
        250,
        62,
        "sense",
        [("th", "Settled"), ("ts", "receipt with recorded outcome")],
        heavy=True,
    )
    f.box(
        430,
        464,
        260,
        62,
        "act",
        [("th", "Unknown"), ("ts", "fenced; never resent")],
        heavy=True,
    )
    notes(
        f,
        562,
        (
            "Stop still works while the output is fenced.",
            "A lost renewal reply is checked with health and leases[] instead.",
        ),
    )
    return f


# -- loss and safe state ----------------------------------------------------------------------

T0, T1, DEADLINE = 190, 690, 470


def loss_and_safe_state() -> Fig:
    title = "A powered GPIO node ends a pulse or hold on its own clock"
    f = Fig(
        "loss-and-safe-state",
        title,
        "Three small timelines on the device's own clock, positions qualitative. A: the agent "
        "goes silent on an owner-armed benign pulse route. After its last call nothing renews "
        "the pulse, the output turns off at the pulse deadline, and the owner's window shuts "
        "at the owner's idle limit. B: the USB data link is cut while the node stays powered. "
        "The hold is not renewed and the output turns off at lease_end. C: the gateway "
        "restarts. The output turns off at lease_end; when the gateway is back it looks the "
        "command up by cmd and cannot recreate the old hold. Spans are owner and device limits, "
        "not measurements. A provider-only loss behind a host that keeps calling is a separate "
        "case that route policy decides. A qualified instrument run follows its controller's "
        "approved outcome instead. Simulated only.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated · GPIO pulse or hold · positions show order, not measured time")
    panels = (
        (
            "A · Agent silent, on an owner-armed benign pulse route",
            "pulse on",
            "pulse deadline",
            "Agent",
            [("dot", 236, "last call"), ("text", DEADLINE + 12, "owner's idle window shuts later")],
        ),
        (
            "B · USB data link cut, node still powered",
            "hold on, not renewed",
            "lease_end",
            "Data link",
            [("cross", 290, "cut")],
        ),
        (
            "C · Gateway restarts",
            "hold on, not renewed",
            "lease_end",
            "Gateway",
            [("cross", 290, "restart"), ("dot", 548, "back: looks up cmd")],
        ),
    )
    y0 = 96
    for head, bar, deadline, lane, events in panels:
        f.text(24, y0 + 12, head, "tz", fg="ink")
        f.text(24, y0 + 46, "Device output", "ts")
        f.box(T0, y0 + 32, DEADLINE - T0, 28, "act", [("ts", bar)], shape="square", pitch=18)
        f.box(DEADLINE, y0 + 32, T1 - DEADLINE, 28, "infra", [("ts", "off: safe state")])
        f.text(24, y0 + 84, lane, "ts")
        f.line(T0, y0 + 84, T1, y0 + 84, "zone")
        f.line(DEADLINE, y0 + 26, DEADLINE, y0 + 98, "co-l")
        f.text(DEADLINE, y0 + 112, deadline, "tc", "middle", fg="co-t")
        for kind, x, label in events:
            if kind == "text":
                f.text(x, y0 + 72, label, "tn")
                continue
            f.mark(x, y0 + 84, kind, "co-l" if kind == "cross" else "line")
            f.text(x + 12, y0 + 70, label, "tn")
        y0 += 140
    f.arrow([(T0, y0), (T1, y0)])
    f.text(T0, y0 + 18, "device time", "tz")
    f.text(T1, y0 + 18, "order only, not to scale", "tr", "end")
    notes(
        f,
        y0 + 52,
        (
            "Spans are owner and device limits, not measurements.",
            "A provider-only loss behind a host that keeps calling is a separate case:",
            "route policy decides. A qualified instrument run follows its controller's",
            "approved outcome instead.",
        ),
    )
    return f


# -- wake path --------------------------------------------------------------------------------


def wake_path() -> Fig:
    title = "A wake needs an eligible route with budget; a storm leaves one summary"
    f = Fig(
        "wake-path",
        title,
        "A decision flow for the simulated watch. A reading becomes a fact. A rule fires after "
        "its hold and cooldown. Is there an eligible, owner-registered wake route? If not, or "
        "if the event is not urgent, it stays in the ledger for a later read or scheduled "
        "summary. If so: is wake budget left? If the budget is spent, the window's firings "
        "collapse into one stored summary with counts. If budget is left, the gateway reserves "
        "it, then sends a wake note, nm.note, to the agent host. A wake note grants no "
        "authority, and whether the host then runs a turn needs its own evidence.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated watch · one rule on one owner-registered route")
    cx = 170
    f.box(40, 100, 260, 48, "sense", [("th", "Reading becomes a fact")])
    f.arrow([(cx, 148), (cx, 186)], "sense")
    f.box(40, 188, 260, 58, "infra", [("th", "Rule fires"), ("ts", "after its hold and cooldown")])
    f.arrow([(cx, 246), (cx, 282)])
    f.diamond(cx, 334, 240, 100, ["Urgent with", "eligible route?"])
    f.arrow([(cx + 120, 334), (430, 334)])
    f.text(360, 320, "no", "tc", "middle")
    f.box(
        432,
        302,
        264,
        64,
        "infra",
        [("th", "Stays in the ledger"), ("ts", "for a later read or summary")],
    )
    f.arrow([(cx, 384), (cx, 428)])
    f.text(cx + 10, 406, "yes", "tc")
    f.diamond(cx, 480, 240, 100, ["Wake budget", "left?"])
    f.arrow([(cx + 120, 480), (430, 480)])
    f.text(360, 466, "spent", "tc", "middle")
    f.box(
        432,
        446,
        264,
        68,
        "infra",
        [("th", "One summary, with counts"), ("ts", "stored for the next read")],
        heavy=True,
    )
    f.arrow([(cx, 530), (cx, 574)], "sense")
    f.text(cx + 10, 552, "yes", "tc")
    f.box(
        40,
        576,
        260,
        62,
        "sense",
        [("th", "Reserve, then wake"), ("ts", "nm.note to the agent host")],
        heavy=True,
    )
    notes(
        f,
        672,
        (
            "A wake note grants no authority. Whether the host then runs a turn needs",
            "its own evidence.",
        ),
    )
    return f


# -- safety four ------------------------------------------------------------------------------

FIRMWARE_FREE = ("the only part that", "does not depend", "on firmware.")


def safety_four() -> Fig:
    title = "The LED stop lives in the circuit, the limits in the Pico, approval at the console"
    f = Fig(
        "safety-four",
        title,
        "An enforcement map for the Pico LED sample. The action path runs left to right: the "
        "agent, which holds no key, asks the gateway; the gateway sends a write with a signed "
        "admission to the Pico firmware; the Pico drives current through the LED circuit on the "
        "bench. Above the gateway, the owner approves at the console and authority service, "
        "which returns the signed admission. The local stop opens contact A in the LED current "
        "path with no network or firmware. Contact B tells the firmware to latch until a reset "
        "by hand. To reach the safe state, each pulse ends at its deadline on the Pico's own "
        "clock, so a lost agent cannot extend it. The Pico enforces owner-set caps on each pulse "
        "and on total on-time. No message can raise them. The owner approves the exact "
        "digest of an agent-written routine at the local console. Each pulse requires a "
        "separate press on the physical button wired to GP10 on the Pico. Resetting the "
        "latch does not confirm a pulse. This simulation uses scripted limits.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated · pico/led-pulse-with-stop · limits are scripted, so none is shown")
    # owner and console
    f.person(46, 104)
    f.text(46, 162, "Owner", "th", "middle")
    f.arrow([(70, 128), (128, 128)], "out")
    f.box(
        130,
        100,
        220,
        58,
        "out",
        [("th", "Console"), ("ts", "and authority service")],
        shape="double",
    )
    f.box(
        380,
        96,
        316,
        110,
        "out",
        [
            ("th", "Local approval"),
            ("ts", "The owner approves the exact digest"),
            ("ts", "of the agent-written routine."),
            ("ts", "Edits require fresh approval."),
        ],
        align="start",
    )
    f.line(350, 128, 380, 128, "pk-l")
    # the action path
    f.box(24, 254, 100, 56, "agent", [("th", "Agent"), ("ts", "no key")], shape="capsule")
    f.arrow([(124, 282), (154, 282)], dash=True)
    f.text(140, 244, "asks", "tn", "middle")
    f.box(156, 254, 120, 56, "infra", [("th", "Gateway"), ("ts", "checks")], shape="square")
    f.arrow([(216, 158), (216, 252)], "out")
    f.text(208, 214, "signed admission", "tn", "end")
    f.arrow([(276, 282), (314, 282)], "act", heavy=True)
    f.text(295, 242, "write", "tc", "middle", fg="co-t")
    f.box(
        316,
        254,
        160,
        56,
        "infra",
        [("th", "Pico firmware"), ("ts", "its own clock")],
        shape="clip",
    )
    f.wire([(476, 282), (522, 282)], "co-l", heavy=True)
    f.text(499, 242, "current", "tc", "middle", fg="co-t")
    f.box(524, 254, 172, 56, "act", [("th", "LED circuit"), ("ts", "on the bench")])
    # Confirmation is a physical input to the Pico, separate from console approval.
    f.arrow([(152, 350), (152, 330), (344, 330), (344, 312)], "sense")
    f.box(
        24,
        350,
        256,
        114,
        "sense",
        [
            ("th", "Button wired to Pico GP10"),
            ("ts", "Each pulse needs a separate"),
            ("ts", "press of the physical button."),
            ("ts", "A reset press does not count."),
        ],
        align="start",
    )
    f.box(
        300,
        350,
        200,
        222,
        "act",
        [
            ("th", "Safe state"),
            ("ts", "Each pulse ends at its"),
            ("ts", "deadline on the Pico's"),
            ("ts", "clock. A lost agent"),
            ("ts", "cannot extend it."),
            ("th", "Device limit"),
            ("ts", "The owner limits each"),
            ("ts", "pulse and total on-time."),
            ("ts", "Messages cannot raise"),
            ("ts", "either limit."),
        ],
        align="start",
    )
    f.line(396, 310, 396, 350, "co-l")
    f.box(
        516,
        350,
        180,
        222,
        "act",
        [
            ("th", "Local stop"),
            ("ts", "Contact A cuts LED"),
            ("ts", "current without a"),
            ("ts", "network. It is"),
            *(("ts", w) for w in FIRMWARE_FREE),
            ("ts", "Contact B tells the"),
            ("ts", "firmware to latch."),
        ],
        align="start",
        heavy=True,
    )
    f.line(606, 310, 606, 350, "co-l")
    notes(
        f,
        502,
        (
            "The agent holds no key.",
            "It cannot approve, raise",
            "a limit or reset the stop.",
        ),
    )
    f.text(24, 610, "Each card connects a safeguard to the part that enforces it.", "tn")
    f.text(24, 630, "Simulated only. No board has run this example.", "tn")
    return f


# -- edge-model pipeline ----------------------------------------------------------------------


def edge_model_pipeline() -> Fig:
    title = "The raw frame stays on the Jetson; the gateway receives a typed inference"
    f = Fig(
        "edge-model-pipeline",
        title,
        "A boundary pipeline. Inside the Jetson worker, which holds frames in memory only: a "
        "camera frame is cropped and masked to the owner's rectangles, a local model pinned by "
        "its digest runs on the masked crop, and it produces a typed claim such as labels, "
        "counts or scores. The normal export crosses the boundary to the gateway as an "
        "inferred fact carrying the model digest and provenance grade. The raw frame stays in "
        "the worker's memory. Only the separate tray camera offers evidence. With a grant, "
        "the requester can use an expiring handle to retrieve a masked crop. The edge worker "
        "advertises no actions. Simulated design and scripted replays.",
    )
    y = f.headline(title)
    scope(f, y, "Simulated design · scripted Jetson replays")
    f.zone(24, 96, 300, 376, "Jetson worker · in memory")
    cx = 174
    f.box(48, 128, 252, 48, "infra", [("th", "Camera frame")], shape="clip")
    f.arrow([(cx, 176), (cx, 212)], "sense")
    f.box(
        48, 214, 252, 58, "infra", [("th", "Crop and mask"), ("ts", "the owner's rectangles only")]
    )
    f.arrow([(cx, 272), (cx, 306)], "sense")
    f.box(48, 308, 252, 58, "infra", [("th", "Local model"), ("ts", "pinned by its digest")])
    f.arrow([(cx, 366), (cx, 396)], "sense")
    f.box(48, 398, 252, 58, "sense", [("th", "Typed claim"), ("ts", "labels, counts or scores")])
    # the default export
    f.arrow([(300, 427), (494, 427)], "sense")
    f.text(410, 393, "Inferred fact", "tc", "middle", fg="te-t")
    f.text(410, 413, "digest and grade", "tc", "middle", fg="te-t")
    f.box(
        496,
        396,
        200,
        62,
        "infra",
        [("th", "Gateway"), ("ts", "records the claim")],
        shape="square",
        heavy=True,
    )
    # This is a different worker. No path leads out of the Jetson's frame buffer.
    f.zone(348, 96, 348, 246, "Separate tray camera only")
    f.box(
        372,
        136,
        300,
        58,
        "out",
        [("th", "Evidence handle"), ("ts", "expires after capture")],
    )
    f.arrow([(406, 194), (406, 260)], "out", dash=True)
    f.text(422, 216, "Request with a valid grant", "tn")
    f.text(422, 236, "and an unexpired handle", "tn")
    f.box(
        372,
        262,
        300,
        58,
        "out",
        [("th", "Masked crop"), ("ts", "sent to the requester")],
    )
    notes(
        f,
        500,
        (
            "The raw frame never leaves the worker's memory.",
            "The edge worker offers no actions and refuses writes.",
        ),
    )
    return f
