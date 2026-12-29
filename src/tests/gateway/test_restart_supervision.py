"""A restarted gateway can read and stop immediately. Only a post-recovery gesture qualifies.

Simulated equipment, the real authority database, and a software WebAuthn authenticator.
"""

import os
from pathlib import Path
from typing import Any

import pytest

from neuromast.contract.messages import Result
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.console import Console, Refused
from neuromast.gateway.driver_host import DriverHost, Reply, SerialSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.records import errors, record_digest
from neuromast.mcp.results import explain

from .rig import AGENT, THING, Rig, installed, record
from .test_authority import challenge
from .test_console import Authenticator
from .test_holds import configure_hold, renew
from .test_loss_matrix import BUDGET_REFILL_MS, GLOW, LOSS_MS, hold, start

KEY = installed()["actions"]["glow"]["nm:site"]["budget_key"]


def reopen(rig: Rig, *, new_link: bool = True) -> Gateway:
    if new_link:
        rig.drivers = DriverHost(rig.wall, monotonic=rig.wall)
        rig.session = SerialSession(rig.cable, THING, rig.authority.link_key(THING))
        rig.session.hello()
        rig.link = rig.drivers.attach(installed(), rig.session, simulated=True)
    rig.gateway = Gateway(rig.journal, rig.drivers, rig.authority, rig.wall)
    return rig.gateway


def lost(rig: Rig) -> Gateway:
    assert start(rig)["state"] == "running"
    rig.advance(LOSS_MS + BUDGET_REFILL_MS)
    rig.port.node.poll()
    assert rig.port.plant.outputs["glow"] is None
    return reopen(rig)


def owner_console(rig: Rig) -> tuple[Console, Authenticator]:
    console = Console(rig.service, 8765, setup_code="enroll")
    owner = Authenticator(console.origin)
    console.register("enroll", owner.create(console.registration_options("enroll")))
    return console, owner


def prompt(rig: Rig) -> str:
    (waiting,) = rig.service.pending()
    assert waiting["kind"] == "presence" and waiting["after_restart"]
    assert waiting["target"] == GLOW and waiting["principal"] == AGENT
    return str(waiting["id"])


def request(cmd: str) -> dict[str, Any]:
    return {
        "cmd": cmd,
        "principal": AGENT,
        "origin": "direct",
        "args": {"on": True},
        "target": GLOW,
    }


def test_only_new_console_supervision_admits_a_distinct_command(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    first_session = rig.session.keys
    gateway = lost(rig)
    assert rig.session.keys != first_session
    rig.service.confirm_presence(AGENT, GLOW)  # Same tick as the later post-recovery gesture.
    assert "Recovering" in str(gateway.describe(AGENT, {})["next"])
    denied = hold(rig, gateway, "too-soon")
    assert denied["refused"]["field"] == "gateway_recovery"
    assert "device health" in explain(denied["refused"])
    assert not rig.service.pending()
    gateway.tick()
    again = hold(rig, gateway, "hold")
    assert again["dup"] and again["state"] == "cancelled" and rig.cable.writes == 1
    assert "local supervision" in str(gateway.describe(AGENT, {})["next"])
    # Host calls can continue through a provider outage. None is a local gesture.
    for _ in range(3):
        rig.authority.seen(AGENT)
    before = rig.session.ids
    answer = hold(rig, gateway, "before-confirmation")
    assert answer["refused"]["field"] == "restart_supervision"
    assert not errors(answer, "tools/nm_request.result.json")
    assert "local console" in explain(answer["refused"])
    assert rig.session.ids == before  # not even a challenge went to the device
    assert rig.journal.count("command") == rig.cable.writes == 1
    assert rig.service.db.execute("SELECT COUNT(*) FROM output_tally").fetchone()[0] == 1

    raw = rig.authority.begin(request("direct"))["refused"]
    assert (raw["enforcer"], raw["field"]) == ("authority", "liveness")
    ident = prompt(rig)
    assert "after gateway recovery" in console.page()
    credential = owner.get(console.approval_options(ident))
    assert console.approve(ident, credential) == {"presence": True}
    assert hold(rig, gateway, "new")["state"] == "running"
    assert rig.cable.writes == rig.journal.count("command") == 2
    assert rig.journal.verify()


def test_an_old_web_authn_prompt_cannot_confirm_a_later_generation(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    console, owner = owner_console(rig)
    first = lost(rig)
    first.tick()
    assert hold(rig, first, "waiting")["refused"]["field"] == "restart_supervision"
    ident = prompt(rig)
    credential = owner.get(console.approval_options(ident))
    old_generation = first.executor.generation

    # The command has settled. Restart both services while the owner is considering the prompt.
    rig.service.close()
    rig.service = Service(tmp_path / "authority.db", rig.wall, monotonic=rig.wall)
    rig.authority = AuthorityClient(InProcess(rig.service), gateway_uid=os.getuid() + 1)
    second = reopen(rig)
    console = Console(rig.service, 8765)
    assert not rig.authority.recovered(old_generation, KEY)
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, second, "not-ready")["refused"]["field"] == "gateway_recovery"
    second.tick()
    assert hold(rig, second, "waiting-again")["refused"]["field"] == "restart_supervision"
    assert prompt(rig) == ident
    with pytest.raises(Refused, match="no live challenge"):
        console.approve(ident, credential)
    credential = owner.get(console.approval_options(ident))

    # This time just the gateway restarts, so the authority still has the old challenge.
    third = reopen(rig)
    third.tick()
    assert hold(rig, third, "third")["refused"]["field"] == "restart_supervision"
    with pytest.raises(Refused, match="changed"):
        console.approve(prompt(rig), credential)
    assert hold(rig, third, "after-old-gesture")["refused"]["field"] == "restart_supervision"
    assert rig.cable.writes == 1
    console.approve(ident, owner.get(console.approval_options(ident)))
    assert hold(rig, third, "after-new-gesture")["state"] == "running"


def test_restart_cannot_renew_a_hold_or_shorten_a_signed_renewal(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    rig.advance(400)
    assert renew(rig, "hold")["state"] == "running"
    gateway = reopen(rig)
    rig.service.confirm_presence(AGENT, GLOW)
    assert renew(rig, "hold")["refused"]["field"] == "gateway_recovery"
    assert rig.journal.count("renewal") == 1
    assert not rig.authority.recovered(gateway.executor.generation, KEY)
    assert rig.authority.begin(request("direct"))["refused"]["field"] == "gateway_recovery"
    stopped = gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "stop"})
    assert stopped["latched"] and rig.port.plant.outputs["glow"] is None
    gateway.tick()
    assert hold(rig, gateway, "still-stopped")["refused"]["reason"] == "stop_latched"
    rig.port.node.local_stop("glow", False)
    rig.advance(1700)  # first admission has expired, renewal still live
    gateway.tick()
    assert hold(rig, gateway, "not-expired")["refused"]["field"] == "gateway_recovery"
    assert not rig.authority.recovered(gateway.executor.generation, KEY)
    rig.advance(BUDGET_REFILL_MS)
    gateway.tick()
    assert hold(rig, gateway, "no-new-presence")["refused"]["field"] == "restart_supervision"
    assert rig.cable.writes == 1


def test_old_begin_and_challenge_cannot_use_new_evidence(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, GLOW)
    old = rig.gateway
    asked = rig.authority.begin(request("in-progress"))
    proof = challenge(rig, asked)
    current = reopen(rig, new_link=False)
    assert current.executor.generation != old.executor.generation
    current.tick()
    assert rig.authority.begin(request("pre-restart-evidence"))["refused"]["field"] == "liveness"
    rig.service.confirm_presence(AGENT, GLOW)
    refused = rig.authority.sign("in-progress", proof)["refused"]
    assert (refused["enforcer"], refused["field"]) == ("authority", "gateway_generation")
    answer = hold(rig, old, "old")
    assert answer["refused"]["field"] == "gateway_generation"
    assert "later gateway" in explain(answer["refused"])
    assert rig.service.db.execute("SELECT COUNT(*) FROM output_tally").fetchone()[0] == 0
    assert hold(rig, current, "current")["state"] == "running"


def test_fresh_presence_still_expires_and_signing_rechecks_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    gateway = lost(rig)
    gateway.tick()
    rig.service.confirm_presence(AGENT, GLOW)
    asked = rig.authority.begin(request("delay"))
    proof = challenge(rig, asked)
    rig.advance(LOSS_MS)
    rig.authority.seen(AGENT)
    assert rig.authority.sign("delay", proof)["refused"]["field"] == "liveness"
    assert hold(rig, gateway, "stale")["refused"]["field"] == "restart_supervision"
    assert rig.cable.writes == 1


def test_unknown_after_device_reboot_stays_fenced_even_after_a_gesture(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    rig.port.reboot()
    rig.advance(LOSS_MS + BUDGET_REFILL_MS)
    gateway = reopen(rig)
    gateway.tick()
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, gateway, "hold")["state"] == "unknown"
    assert hold(rig, gateway, "again")["refused"]["reason"] == "fenced"
    assert rig.authority.begin(request("direct"))["refused"]["field"] == "gateway_recovery"
    assert gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "off"})["latched"]
    assert not rig.service.pending() and rig.cable.writes == 1


@pytest.mark.parametrize("defect", ["lost", "boot", "fw", "latched", "lease", "shape"])
def test_recovery_needs_current_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, defect: str
) -> None:
    rig = Rig(tmp_path)
    gateway = lost(rig)
    health = rig.drivers.health

    def changed(thing: str) -> Reply:
        result = health(thing)
        assert isinstance(result, Result)
        if defect == "lost":
            return None
        data = dict(result.result)
        if defect == "shape":
            data.pop("latched")
        if defect == "boot":
            data["boot"] = "another"
        if defect == "fw":
            data["fw"] = "sha256:" + "0" * 64
        if defect == "latched":
            data["latched"] = ["glow"]
        if defect == "lease":
            data["leases"] = [{"ref": "glow", "cmd": "old", "lease_end": 1000}]
        return Result(0, data)

    with monkeypatch.context() as patch:
        patch.setattr(rig.drivers, "health", changed)
        gateway.tick()
        assert hold(rig, gateway, "unproven")["refused"]["field"] == "gateway_recovery"
    rig.service.confirm_presence(AGENT, GLOW)
    gateway.tick()
    assert hold(rig, gateway, "need-local")["refused"]["field"] == "restart_supervision"
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, gateway, "new")["state"] == "running"


@pytest.mark.parametrize("alias", [True, False])
def test_budget_key_covers_aliases_and_leaves_independent_holds_available(
    tmp_path: Path, alias: bool
) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    grant = rig.service.console_grant(record("grant.json")["id"])
    assert grant is not None
    thing = installed()
    dimmer = f"{THING}/dimmer"
    if alias:
        thing["actions"]["dimmer"]["nm:site"]["budget_key"] = KEY
    key = thing["actions"]["dimmer"]["nm:site"]["budget_key"]
    grant["effects"].append(grant["effects"][-1] | {"target": dimmer, "budget_key": key})
    rig.service.put_thing(thing)
    rig.link.description = thing
    rig.service.put_grant(grant | {"digest": record_digest(grant)})
    rig.advance(LOSS_MS + BUDGET_REFILL_MS)
    gateway = reopen(rig, new_link=False)
    rig.service.confirm_presence(AGENT, dimmer)
    params = rig.ask("dim", 1) | {"target": dimmer, "args": {"level_pct": 20}}

    def dim() -> dict[str, Any]:
        return dict(gateway.request(AGENT, params))

    if alias:
        assert dim()["refused"]["field"] == "gateway_recovery"
        gateway.tick()
        assert dim()["refused"]["field"] == "restart_supervision"
        rig.service.confirm_presence(AGENT, GLOW)  # different target, same physical output
        assert dim()["refused"]["field"] == "restart_supervision"
        rig.service.confirm_presence(AGENT, dimmer)
    assert dim()["state"] == "running"


def test_restart_does_not_extend_idle_transport_window(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert start(rig)["state"] == "running"
    rig.advance(LOSS_MS + BUDGET_REFILL_MS)
    rig.service.put_grant(record("grant.json"))
    gateway = reopen(rig)
    gateway.tick()
    assert rig.pulse("late")["refused"]["field"] == "armed.idle_close_s"
    assert rig.cable.writes == 1


def test_supervision_outage_refuses_without_reserving_and_never_disables_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    gateway = lost(rig)
    gateway.tick()

    def unavailable(*args: str) -> bool:
        raise OSError("authority unavailable")

    monkeypatch.setattr(rig.authority, "supervised", unavailable)
    refused = hold(rig, gateway, "unavailable")["refused"]
    assert (refused["reason"], refused["field"]) == ("fault", "authority")
    assert rig.journal.count("command") == rig.cable.writes == 1
    assert gateway.request(AGENT, {"action": "stop", "scope": GLOW, "cmd": "off"})["latched"]


def test_current_signed_lifetime_alone_forces_recovery(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    configure_hold(rig, "glow")
    rig.service.confirm_presence(AGENT, GLOW)
    asked = rig.authority.begin(request("signed"))
    assert "adm" in rig.authority.sign("signed", challenge(rig, asked))
    assert not rig.journal.count("command") and not rig.cable.writes
    gateway = reopen(rig)
    gateway.tick()
    assert hold(rig, gateway, "before-deadline")["refused"]["field"] == "gateway_recovery"
    rig.service.confirm_presence(AGENT, GLOW)
    rig.advance(LOSS_MS + BUDGET_REFILL_MS)
    gateway.tick()
    assert hold(rig, gateway, "after-deadline")["refused"]["field"] == "restart_supervision"
    assert not rig.cable.writes


def test_another_restart_after_confirmation_still_requires_recovery(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    first = lost(rig)
    first.tick()
    rig.service.confirm_presence(AGENT, GLOW)
    assert rig.authority.supervised(first.executor.generation, AGENT, GLOW)
    second = reopen(rig)
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, second, "early")["refused"]["field"] == "gateway_recovery"
    second.tick()
    assert hold(rig, second, "late")["refused"]["field"] == "restart_supervision"
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, second, "current")["state"] == "running"
    assert "local supervision" not in str(second.describe(AGENT, {})["next"])


def test_unsettled_off_command_cannot_make_a_hold_ready(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    configure_hold(rig, "glow")
    rig.journal.append(
        "command",
        {
            "cmd": "unsettled",
            "principal": AGENT,
            "state": "dispatching",
            "target": GLOW,
            "args": {"on": False},
            "canonical": "on=b:0",
            "reservation": {"budget_key": KEY, "amount": {"on_ms": 0}, "state": "held"},
            "boot": rig.session.boot,
        },
        key="unsettled",
    )
    gateway = reopen(rig)
    gateway.tick()
    rig.service.confirm_presence(AGENT, GLOW)
    assert hold(rig, gateway, "new")["refused"]["reason"] == "fenced"
    assert rig.authority.begin(request("direct"))["refused"]["field"] == "gateway_recovery"
    assert not rig.cable.writes and not rig.service.pending()
