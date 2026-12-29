"""The public API: one function, one client, one options type; refusals are values. Simulated."""

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

import neuromast
from neuromast import Client, NeuromastError, Options, Refusal, ServerError, ToolError

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """One simulator home for the module; the first server's start pairs it."""
    yield tmp_path_factory.mktemp("neuromast") / "sim"


async def lamp_of(client: Client) -> str:
    """The simulated plant's lamp, from the site card."""
    things = cast(list[dict[str, str]], (await client.describe())["things"])
    return f"{things[0]['id']}/lamp"


def test_the_public_surface_is_all_and_every_error_is_a_neuromast_error() -> None:
    assert sorted(neuromast.__all__) == [
        "Client",
        "NeuromastError",
        "Options",
        "Refusal",
        "ServerError",
        "ToolError",
        "__version__",
        "observe",
    ]
    assert all(getattr(neuromast, name) is not None for name in neuromast.__all__)
    assert issubclass(ServerError, NeuromastError) and issubclass(ToolError, NeuromastError)
    with pytest.raises(AttributeError):
        neuromast.__getattr__("Gateway")


def test_observe_reads_the_simulator_once(home: Path) -> None:
    facts = neuromast.observe(Options(home=home))
    soil = next(fact for fact in facts if fact["fact"] == "soil_raw")
    assert soil["kind"] == "measured" and soil["simulated"] is True and "observed" in soil


async def test_the_default_client_cannot_act_and_says_so_as_a_value(home: Path) -> None:
    async with Client(Options(home=home)) as client:
        lamp = await lamp_of(client)
        answer = await client.request(lamp, {"for_ms": 100}, dry_run=True)
    assert isinstance(answer, Refusal)
    assert (answer.reason, answer.field, answer.retry) == ("denied", "scope", "after_owner")
    assert answer.value == ["act"] and answer.bound == ["observe"]
    assert answer.explanation.endswith("serve with --act for the act grant.")


async def test_an_act_client_gets_the_bound_and_can_stop(home: Path) -> None:
    async with Client(Options(home=home, act=True)) as client:
        lamp = await lamp_of(client)
        over = await client.request(lamp, {"for_ms": 900}, dry_run=True)
        live = await client.request(lamp, {"for_ms": 900})
        stopped = await client.stop(lamp)
    assert isinstance(over, Refusal)
    assert (over.reason, over.field, over.value, over.bound, over.unit) == (
        "out_of_range",
        "for_ms",
        900,
        500,
        "ms",
    )
    assert over.explanation.endswith(
        "Next: never resend this value; send a new cmd within the bound."
    )
    assert isinstance(live, Refusal)  # the authority service shares this account (SP-24)
    assert not isinstance(stopped, Refusal) and stopped["latched"] is True


async def test_command_reads_the_recorded_outcome_and_names_an_unknown_cmd(
    tmp_path: Path,
) -> None:
    async with Client(Options(home=tmp_path / "sim", act=True)) as client:
        lamp = await lamp_of(client)
        live = await client.request(lamp, {"for_ms": 400}, cmd="api-live-1")
        recorded = await client.command("api-live-1")
        missing = await client.command("api-never-sent")
    assert isinstance(live, Refusal)  # the simulator's authority shares the server's account
    assert (live.enforcer, live.field, live.retry) == ("authority", "authority", "after_owner")
    assert "server's own account" in live.explanation
    assert "ask the owner" not in live.explanation
    assert not isinstance(recorded, Refusal) and recorded["cmd"] == "api-live-1"
    assert recorded["refused"] == {
        "reason": "denied",
        "field": "authority",
        "enforcer": "authority",
        "retry": "after_owner",
    }
    assert str(recorded["receipt"]).startswith("rcpt:0")
    assert isinstance(missing, Refusal) and (missing.reason, missing.field) == (
        "unsupported",
        "cmd",
    )
    # A lookup miss says nothing about whether a request reached the device.
    assert missing.explanation == (
        "Refused by gateway: this lookup found no receipt for the cmd. Next: if this was a "
        "stop, use the local stop immediately. Check the original cmd and gateway. An early "
        "scope check can reject a request before logging. A stop refusal can have a receipt. "
        "Do not resend an uncertain request."
    )


def test_options_pass_the_simulators_fixtures_to_the_server() -> None:
    command = Options(soil="open", lose_reply=2, tick_ms=60000).command()
    assert command[3:5] == ["serve", "--sim"]
    for flag, value in (("--soil", "open"), ("--lose-reply", "2"), ("--tick", "60000")):
        assert command[command.index(flag) + 1] == value
    plain = Options().command()
    assert not {"--soil", "--lose-reply", "--tick"} & set(plain)


@pytest.mark.parametrize(
    "url",
    [
        "http://192.0.2.10/mcp",
        "http://127.0.0.1@192.0.2.1/mcp",
        "http://user@127.0.0.1/mcp",
        "http://127.0.0.1/mcp?token=value",
    ],
)
async def test_http_options_reject_remote_or_credential_bearing_urls(url: str) -> None:
    with pytest.raises(ValueError, match="HTTP loopback"):
        async with Client(Options(url=url)):
            pytest.fail("accepted an unsupported HTTP endpoint")


async def test_a_server_that_does_not_start_is_a_server_error() -> None:
    failing = Options(server=[sys.executable, "-c", "raise SystemExit(3)"], timeout_s=5)
    with pytest.raises(ServerError):
        async with Client(failing):
            pass


def test_a_refusal_to_retry_later_says_how_long_to_wait() -> None:
    later = Refusal.of(
        {"reason": "busy", "enforcer": "device", "retry": "later", "retry_after_ms": 2000}
    )
    assert later.retry_after_ms == 2000 and later.explanation.endswith("retry after 2000 ms.")
    assert (
        Refusal.of({"reason": "busy", "enforcer": "device", "retry": "never"}).retry_after_ms
        is None
    )
