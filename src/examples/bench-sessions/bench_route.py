"""Pair one reviewed board and expose its measured inputs on a local, read-only MCP route."""

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any, cast

import anyio

from neuromast import Client, Options, Refusal
from neuromast.bookcase.gateway import SETTINGS, exclusive
from neuromast.bookcase.links import ReadSession, open_worker
from neuromast.bookcase.owner import pair, provision
from neuromast.bookcase.watch import PLANT, ROOM
from neuromast.conformance.transport import Target, open_target
from neuromast.contract.canonical import Json, digest
from neuromast.contract.messages import Error
from neuromast.gateway import AuthorityClient, ChildProcess, DriverHost, Gateway, Journal
from neuromast.gateway.admission import InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import SerialSession
from neuromast.gateway.records import errors
from neuromast.gateway.times import system_clock
from neuromast.owner import private
from neuromast.wiring import AUTHORITY, JOURNAL, JOURNAL_KEY, TOKENS, Local, Opened, read_private

PROFILES = {
    "enviro-plus": ("pico", ROOM),
    "room-sensor": ("esp32", ROOM),
    "picobricks-read-reduced": ("pico", PLANT),
    "picobricks-read-sensors": ("pico", PLANT),
    "bench-led": ("pico", ROOM),
    "c3-button-led": ("esp32", ROOM),
    "keypad-status-board": ("pico", ROOM),
}
PROFILE_OUTPUTS = {
    "bench-led": "lamp",
    "c3-button-led": "lamp",
    "keypad-status-board": "pads",
}
HOME_ENV = "NEUROMAST_BENCH_HOME"
ROUTE = "bench-route.json"


def approved_bundle(profile: str, bundle: Path, port: str) -> tuple[dict[str, Any], list[str]]:
    family, role = PROFILES[profile]
    build = json.loads((bundle / f"{family}-build.json").read_text())
    manifest = (bundle / "manifest.json").read_bytes()
    maker = json.loads(manifest)
    if (
        build["board"] != profile
        or errors(maker, "manifest.schema.json")
        or not maker["version"]["model"].startswith(f"nm-{profile}@")
        or maker.get("nm:compute")
    ):
        raise ValueError("bundle does not match the selected bench profile")
    actions = set(maker.get("actions", {}))
    output = PROFILE_OUTPUTS.get(profile)
    if actions != ({output} if output is not None else set()):
        raise ValueError("actions do not match the reviewed bench profile")
    properties: dict[str, dict[str, Any]] = maker["properties"]
    if not properties or any(
        prop.get("readOnly") is not True or prop.get("nm:kind") != "measured"
        for prop in properties.values()
    ):
        raise ValueError("the bench route accepts only measured inputs")
    # Keep the digest and refs of the original manifest, even for an unloaded output profile.
    # Its MCP projection contains only inputs. The serial session independently blocks writes.
    approved = {
        "@context": [
            "https://www.w3.org/2022/wot/td/v1.1",
            "https://neuromast.example/ns/v0.5/context.jsonld",
        ],
        "id": "urn:nm:thing:" + "0" * 16,
        "title": maker["title"],
        "version": maker["version"] | {"instance": "1"},
        "base": f"nm+serial://{role}/",
        "securityDefinitions": {"paired": {"scheme": "psk"}},
        "security": ["paired"],
        "nm:site": {
            "installation": role,
            "binding": "serial/nm05",
            "sec": "wired",
            "attest": "vouched",
            "signer": "gateway:bench",
            "locator": port,
            "manifest": digest(manifest),
            "fw": build["fw"],
        },
        "properties": {
            name: prop
            | {
                "forms": [{"href": name, "op": ["readproperty", "observeproperty"]}],
                "nm:site": {"subject": role},
            }
            for name, prop in properties.items()
        },
        "actions": {},
    }
    if problems := errors(approved, "installed-description.schema.json"):
        raise ValueError(f"invalid bench description: {problems[0]}")
    return approved, sorted([*properties, *actions])


def pair_bundle(home: Path, profile: str, bundle: Path, port: str, *, simulated: bool) -> str:
    """Keep the pairing secret with the authority and save a private link-only file for e2e."""
    os.umask(0o077)
    if not home.is_dir() or home.stat().st_mode & 0o077:
        raise ValueError("create a private bench directory with mktemp -d")
    target = Target.parse(f"serial:{port}")
    approved, refs = approved_bundle(profile, bundle, port)
    with exclusive(home):
        if (home / AUTHORITY).exists():
            raise ValueError("this bench directory has already attempted a pairing")
        with closing(Service(home / AUTHORITY, system_clock)) as service:
            with open_target(target) as connection:
                thing = pair(service, connection, approved)
            installed = approved | {"id": thing}
            provision(home, service, [installed], [port], isolated=False, simulated=simulated)
            link = AuthorityClient(InProcess(service)).link_key(thing)
            private(home / "link.hex", link.hex() + "\n")
            private(home / ROUTE, json.dumps({"installed": installed, "refs": refs}))
    return thing


def open_gateway(home: Path) -> Opened:
    route = json.loads((home / ROUTE).read_text())
    simulated = json.loads((home / SETTINGS).read_text())["simulated"]
    # A scripted PTY only advances its device clock when the fixture tells it to.
    # Host scheduling delays must not age that observation while the client connects.
    snapshot_at = system_clock()

    def clock() -> int:
        return snapshot_at if simulated else system_clock()

    installed, refs = route["installed"], route["refs"]
    thing, site = installed["id"], installed["nm:site"]
    with ExitStack() as stack:
        stack.enter_context(exclusive(home))
        key = bytes.fromhex(read_private(home / JOURNAL_KEY))
        authority = AuthorityClient(stack.enter_context(closing(ChildProcess(home / AUTHORITY))))
        port = stack.enter_context(closing(open_worker(site["locator"])))
        session = ReadSession(port, thing, authority.link_key(thing), list(installed["properties"]))
        hello_at = clock()
        session.hello()
        description = session.call("describe", {}).result
        if (
            description.get("model") != installed["version"]["model"]
            or description.get("fw") != site["fw"]
            or description.get("manifest") != site["manifest"]
            or sorted(cast(list[str], description["refs"])) != refs
        ):
            raise ValueError("authenticated board identity differs from the reviewed bundle")
        drivers = DriverHost(clock)
        link = drivers.attach(installed, session, simulated)
        link.wall_at_hello = hello_at
        journal = stack.enter_context(closing(Journal(home / JOURNAL, key, clock)))
        gateway = Gateway(journal, drivers, authority, clock, site="bench")
        gateway.tick()
        if link.health != "ok":
            raise OSError("the paired board did not complete its authenticated read")
        return gateway, stack.pop_all().close


def factory() -> Local:
    """Start the paired single-board route through the Neuromast CLI."""
    home = Path(os.environ[HOME_ENV])
    return Local(lambda: open_gateway(home), json.loads(read_private(home / TOKENS)))


def device_limit(home: Path) -> None:
    """Run one fixed, authenticated device-only dry check without an admission or signer."""
    gateway, close = open_gateway(home)
    try:
        (link,) = gateway.drivers.links.values()
        profile = link.description["version"]["model"].partition("@")[0].removeprefix("nm-")
        if PROFILE_OUTPUTS.get(profile) != "lamp":
            raise ValueError("the device dry check needs a bench LED profile")
        session = link.session
        if not isinstance(session, ReadSession):
            raise ValueError("no authenticated bench serial session")
        health = session.call("health", {}).result
        if health["latched"] or health["inhibited"] or health["leases"]:
            raise ValueError("the latch and budget inhibit must be clear and leases empty")
        # Keep this fixed and outside MCP. Only the link-authenticated dry frame can leave here.
        reply = SerialSession.call(
            session,
            "write",
            {
                "dry": True,
                "ref": "lamp",
                "args": {"for_ms": 900},
                "cmd": "bench-device-limit",
                "rev": health["rev"],
            },
        )
        refused: Mapping[str, Json] = (
            reply.refusal.data if isinstance(reply, Error) and reply.refusal else {}
        )
        print(
            json.dumps(
                {
                    "evidence": "simulated" if link.simulated else "real",
                    "boot": health["boot"],
                    "rev": health["rev"],
                    "refused": refused,
                },
                indent=2,
            )
        )
        expected = {
            "reason": "out_of_range",
            "enforcer": "device",
            "field": "for_ms",
            "value": 900,
            "bound": 500,
            "unit": "ms",
            "dry": True,
        }
        if any(refused.get(key) != value for key, value in expected.items()):
            raise ValueError("the board did not give the expected device limit refusal")
    finally:
        close()


async def observe(home: Path, command: Sequence[str]) -> None:
    """Start the specified stdio gateway, then export one measured snapshot and its cursor."""
    env = ["env", f"{HOME_ENV}={home.resolve()}", f"PYTHONPATH={Path(__file__).resolve().parent}"]
    env.extend(
        f"{key}={os.environ[key]}"
        for key in ("UV_PYTHON", "UV_PROJECT_ENVIRONMENT")
        if key in os.environ
    )
    async with Client(Options(server=[*env, *command])) as client:
        first = await client.describe()
        if first["scopes"] != ["observe"]:
            raise ValueError("the bench route must have observe scope only")
        (thing,) = cast(list[dict[str, str]], first["things"])
        detail = await client.describe("thing", thing["id"])
        snapshot = await client.call("nm_observe", {"mode": "snapshot"})
        if isinstance(snapshot, Refusal):
            raise ValueError(snapshot.explanation)
        print(
            json.dumps(
                {
                    "evidence": "simulated" if first["simulated"] else "real",
                    "description": detail,
                    "snapshot": snapshot,
                },
                indent=2,
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commission = commands.add_parser("pair", help="pair the exact reviewed serial bundle")
    commission.add_argument("home", type=Path)
    commission.add_argument("profile", choices=PROFILES)
    commission.add_argument("bundle", type=Path)
    commission.add_argument("port")
    commission.add_argument("--simulated", action="store_true", help="label a PTY fixture")
    read = commands.add_parser("observe", help="start the read-only gateway and read one snapshot")
    read.add_argument("home", type=Path)
    read.add_argument("server", nargs=argparse.REMAINDER)
    preview = commands.add_parser("device-limit", help="check only the fixed oversized dry pulse")
    preview.add_argument("home", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "pair":
            thing = pair_bundle(
                args.home, args.profile, args.bundle, args.port, simulated=args.simulated
            )
            print(f"{'simulated' if args.simulated else 'real'} paired {thing}")
        elif args.command == "observe":
            anyio.run(observe, args.home, args.server)
        else:
            device_limit(args.home)
    except (OSError, EOFError, ValueError) as error:
        parser.exit(1, f"bench route: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
