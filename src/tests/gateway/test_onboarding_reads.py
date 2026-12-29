"""Scripted camera inventory and explicit link loss through the normal gateway reads."""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.canonical import Json
from neuromast.contract.messages import Notification, Result
from neuromast.gateway.inventory import capture_detail
from neuromast.gateway.journal import Entry, Record
from neuromast.gateway.records import errors, record_digest
from neuromast.gateway.times import iso

from .rig import AGENT, FIXTURES, Rig, record
from .rig import THING as PLANT

THING = "urn:nm:thing:2f6d0b93a1c4e857"
DECOY = "urn:nm:thing:2f6d0b93a1c4e858"
ROUTE = "nm+stdio://tray-1/"
REF = "tray_frame"
SHA = "sha256:" + "a" * 64


class CameraLink:
    boot = "scripted-boot"
    tick = 0

    def __init__(self, rig: Rig):
        self.rig = rig
        self.started = rig.wall()
        self.online = True
        self.frame_tick: int | None = None
        self.missing: str | None = None
        self.seq = 0

    def call(self, method: str, params: Mapping[str, object]) -> Result:
        if not self.online:
            raise ConnectionError("scripted camera link unplugged")
        if method == "health":
            return Result(1, {"rev": 1})
        self.seq += 1
        tick = self.rig.wall() - self.started
        common: dict[str, Json] = {"boot": self.boot, "seq": self.seq, "tick": tick, "pack": []}
        if self.missing:
            return Result(1, common | {"unknown": [{"n": REF, "why": self.missing}]})
        frame = tick if self.frame_tick is None else self.frame_tick
        return Result(
            1,
            common
            | {
                "captures": [
                    {
                        "n": REF,
                        "handle": "ev:scripted",
                        "bytes": 20,
                        "digest": SHA,
                        "media": "image/jpeg",
                        "frame": frame,
                        "expires": tick + 10_000,
                    }
                ]
            },
        )

    def notices(self) -> list[Notification]:
        return []


def add_camera(rig: Rig) -> tuple[dict[str, Any], CameraLink]:
    description: dict[str, Any] = json.loads((FIXTURES / "nm-sim-tray.installed.json").read_text())
    description["properties"] = {REF: description["properties"][REF]}
    grant = record("grant.json")
    grant["subjects"] = ["tray"]
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    session = CameraLink(rig)
    rig.drivers.attach(description, session, simulated=True)
    return description, session


def capture(rig: Rig) -> dict[str, Any]:
    view: Any = rig.gateway.observe(AGENT, {"mode": "snapshot", "subject": "tray"})
    assert errors(view, "tools/nm_observe.result.json") == []
    (fact,) = view["facts"]
    return fact


def test_inventory_has_an_explicit_absent_result(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    card: Any = rig.gateway.describe(AGENT, {})
    assert errors(card, "tools/nm_describe.result.json") == []
    assert card["cameras"]["state"] == "absent"
    assert card["cameras"]["nodes"] == []
    assert card["cameras"]["reason"] and card["cameras"]["cause"] and card["cameras"]["next"]


@pytest.mark.parametrize(
    ("reason", "state"),
    [
        ("open_circuit", "absent"),
        ("warming_up", "busy"),
        ("fault", "permission_denied"),
        ("no_response", "no_frame"),
    ],
)
def test_camera_inventory_separates_capture_failures(
    tmp_path: Path, reason: str, state: str
) -> None:
    rig = Rig(tmp_path)
    _, camera = add_camera(rig)
    camera.missing = reason
    rig.gateway.tick()
    card: Any = rig.gateway.describe(AGENT, {})
    assert errors(card, "tools/nm_describe.result.json") == []
    (node,) = card["cameras"]["nodes"]
    (input_,) = node["captures"]
    assert (node["id"], node["simulated"], input_["ref"]) == (THING, True, REF)
    assert (input_["state"], input_["reason"]) == (state, reason)
    assert input_["cause"] and input_["next"]
    if state == "busy":
        assert input_["next"].startswith("Wait for the other client")
        assert "owner" in input_["next"] and "read again" in input_["next"]
    # The registry code is named beside the condition, so the two never read as a contradiction.
    assert reason in input_["cause"]
    fact = capture(rig)
    assert (fact["state"], fact["why"]) == ("unknown", reason)
    assert fact["detail"] == f"Camera state {state}. {input_['cause']} {input_['next']}"
    assert "device link was lost" not in fact["detail"]
    assert card["next"] == (
        f"{node['title']} ({THING}) {REF} is {state}: {input_['cause']} {input_['next']}"
    )


def test_no_frame_is_not_a_lost_link_although_both_carry_no_response(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, camera = add_camera(rig)
    camera.missing = "no_response"
    rig.gateway.tick()
    card: Any = rig.gateway.describe(AGENT, {})
    no_frame = card["cameras"]["nodes"][0]["captures"][0]
    assert no_frame["state"] == "no_frame" and "this link is not lost" in no_frame["cause"]
    camera.online = False
    rig.drivers.health(THING)
    card = rig.gateway.describe(AGENT, {})
    lost = card["cameras"]["nodes"][0]["captures"][0]
    assert lost["state"] == "unknown" and lost["cause"] == "The device link was lost."
    assert capture(rig)["detail"] != capture_detail("no_response")


def test_a_stale_frame_names_no_device_reason(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    _, camera = add_camera(rig)
    rig.gateway.tick()
    camera.online = False  # No newer sample, and no tick notices the loss either.
    rig.advance(700_000)
    card: Any = rig.gateway.describe(AGENT, {})
    (input_,) = card["cameras"]["nodes"][0]["captures"]
    assert errors(card, "tools/nm_describe.result.json") == []
    assert input_["state"] == "no_frame" and "reason" not in input_
    assert "older than" in input_["cause"] and "is no_frame" in card["next"]


def add_decoy(rig: Rig, description: dict[str, Any], route: str) -> CameraLink:
    decoy = json.loads(json.dumps(description))
    decoy |= {"id": DECOY, "title": "Decoy camera", "base": route}
    for prop in decoy["properties"].values():
        prop["nm:site"]["subject"] = "decoy"
    session = CameraLink(rig)
    rig.drivers.attach(decoy, session, simulated=True)
    return session


def conflicts(card: Any) -> dict[str, Any]:
    assert errors(card, "tools/nm_describe.result.json") == []
    return {node["id"]: node.get("route_conflict") for node in card["cameras"]["nodes"]}


def test_a_second_identity_on_a_cameras_route_is_flagged_on_both(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    description, _ = add_camera(rig)
    add_decoy(rig, description, "nm+stdio://tray-2/")
    rig.gateway.tick()
    card: Any = rig.gateway.describe(AGENT, {})
    assert conflicts(card) == {THING: None, DECOY: None}
    assert card["next"] == "none"

    rig.drivers.links[DECOY].description["base"] = ROUTE
    card = rig.gateway.describe(AGENT, {})
    flagged = conflicts(card)
    assert flagged[THING]["with"] == [DECOY] and flagged[DECOY]["with"] == [THING]
    assert {flagged[THING]["route"], flagged[DECOY]["route"]} == {ROUTE}
    assert f"Decoy camera ({DECOY}) also advertises {ROUTE}." == flagged[THING]["cause"]
    assert "by its id, not its route" in flagged[THING]["next"]
    assert card["next"].count("route conflict") == 1 and DECOY in card["next"]


def test_a_route_taken_from_a_moved_camera_is_flagged_on_both(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    description, _ = add_camera(rig)
    add_decoy(rig, description, "nm+stdio://tray-2/")
    rig.drivers.links[THING].description["base"] = "nm+stdio://elsewhere/"
    rig.drivers.links[DECOY].description["base"] = ROUTE
    flagged = conflicts(rig.gateway.describe(AGENT, {}))
    assert flagged[THING]["cause"] == (
        f"Decoy camera ({DECOY}) now advertises {ROUTE}, the route installed for this camera, "
        "which now advertises nm+stdio://elsewhere/."
    )
    assert flagged[DECOY]["cause"] == (
        f"This camera advertises {ROUTE}, the route installed for "
        f"Calibration tray camera (simulated worker) ({THING})."
    )
    # A route that only ever belonged to another camera's installation is not a conflict.
    rig.drivers.links[DECOY].description["base"] = "nm+stdio://tray-3/"
    assert conflicts(rig.gateway.describe(AGENT, {})) == {THING: None, DECOY: None}


def test_the_card_names_a_scope_the_grant_no_longer_holds(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert rig.gateway.describe(AGENT, {})["next"] == "none"
    grant = record("grant.json")
    narrower = grant | {"revision": 5, "scopes": ["observe", "watch", "stop", "setup"]}
    rig.service.put_grant(narrower | {"digest": record_digest(narrower)})
    card: Any = rig.gateway.describe(AGENT, {"what": "thing", "id": PLANT})
    assert not errors(card, "tools/nm_describe.result.json")
    # The new grant still lists a budget for this target, but cannot use it.
    assert narrower["effects"] and card["left"]["effects"] == []
    assert card["next"] == (
        "Your grant changed from revision 4 to 5. It no longer includes the act scope, so "
        "nm_routine is refused. Only action stop remains available on nm_request. "
        "Ask the owner; only the console can change this."
    )
    wider = grant | {"revision": 6, "scopes": ["observe", "watch", "act", "stop", "setup"]}
    rig.service.put_grant(wider | {"digest": record_digest(wider)})
    card = rig.gateway.describe(AGENT, {})
    assert card["left"]["effects"][0]["starts_left"] == 40
    assert card["next"] == "Your grant changed from revision 5 to 6. It now includes act."
    same = wider | {"revision": 7}
    rig.service.put_grant(same | {"digest": record_digest(same)})
    assert "Its scopes are unchanged" in str(rig.gateway.describe(AGENT, {})["next"])
    acting = wider | {"revision": 8, "scopes": ["observe", "watch", "act", "setup"]}
    rig.service.put_grant(acting | {"digest": record_digest(acting)})
    card = rig.gateway.describe(AGENT, {})
    assert "The act scope still allows nm_request action stop" in card["next"]
    stopped = rig.gateway.request(
        AGENT, {"action": "stop", "scope": f"{PLANT}/all", "cmd": "stop-with-act"}
    )
    assert stopped["state"] == "safe"


def test_link_loss_preserves_the_last_frame_and_rejects_a_replay_after_reconnect(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    description, first = add_camera(rig)
    rig.gateway.tick()
    fresh = capture(rig)
    assert fresh["state"] == "fresh"
    cursor = f"j{rig.journal.head()}"
    rig.advance(2500)
    first.online = False
    assert rig.drivers.health(THING) is None  # loss away from the scheduled poll
    lost = capture(rig)
    assert lost["state"] == "unknown" and lost["value"] is None
    assert lost["why"] == "no_response" and "device link was lost" in lost["detail"]
    assert lost["last_valid"] == {
        "value": fresh["value"],
        "observed": fresh["observed"],
        "age_ms": 2500,
    }
    delta: Any = rig.gateway.observe(
        AGENT, {"mode": "changes", "cursor": cursor, "subject": "tray"}
    )
    assert delta["facts"] == [lost]
    rig.advance(1000)
    assert capture(rig)["last_valid"]["age_ms"] == 3500

    # Same device and boot, with a new sequence. Its buffered frame still predates the hello.
    second = CameraLink(rig)
    second.seq = first.seq
    second.frame_tick = 0
    rig.drivers.attach(description, second, simulated=True)
    rig.advance(1000)
    rig.gateway.tick()
    assert capture(rig)["state"] == "unknown"
    second.frame_tick = None
    rig.advance(1000)
    rig.gateway.tick()
    recovered = capture(rig)
    assert recovered["producer"] == fresh["producer"]
    assert recovered["state"] == "fresh" and recovered["observed"] == iso(rig.wall())


def test_stop_reassertion_precedes_a_failing_telemetry_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(tmp_path)
    rig.gateway.tick()
    rig.cable.lose.add("stop")
    events: list[str] = []
    send, append = rig.cable.write, rig.journal.append_many

    def device(data: bytes) -> None:
        if b'"method":"stop"' in data:
            events.append("stop")
        send(data)

    def journal(records: Sequence[Record]) -> list[Entry]:
        if records and records[0][0] == "fact":
            events.append("telemetry")
            raise sqlite3.OperationalError("scripted telemetry failure")
        return append(records)

    monkeypatch.setattr(rig.cable, "write", device)
    monkeypatch.setattr(rig.journal, "append_many", journal)
    result = rig.gateway.request(
        AGENT, {"action": "stop", "scope": f"{PLANT}/all", "cmd": "onboard-stop"}
    )
    assert result["state"] == "unknown"  # Both scripted replies were lost.
    assert events == ["stop", "stop", "telemetry"]
    assert rig.port.node.latched
    with pytest.raises(OSError, match="could not record a link loss"):
        rig.gateway.observe(AGENT, {"mode": "snapshot"})
