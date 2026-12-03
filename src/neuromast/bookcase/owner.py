"""Local owner console commands for pairing and provisioning the read-only bookcase."""

import argparse
import json
import os
import secrets
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from neuromast.conformance.transport import TIMEOUT_S, Exchange, Port, Target, open_target
from neuromast.contract.canonical import digest
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import errors, record_digest
from neuromast.gateway.setup import LABELS, MIN_SAMPLES, Commissioning
from neuromast.gateway.state import WorldState
from neuromast.gateway.times import DAY_MS, iso, system_clock
from neuromast.owner import private
from neuromast.wiring import (
    AUTHORITY,
    JOURNAL,
    JOURNAL_KEY,
    READ_TOKEN,
    TOKENS,
    read_private,
    read_token,
    token_digest,
)

from .gateway import SETTINGS, bookcase_home, checked_descriptions, exclusive
from .links import Links, candidates
from .watch import DRY_PIN, ORDINARY, PLANT, PRIMARY, QUOTA, READER, RESERVED, ROOM

SECOND_TOKEN = "reader.token"


class PairPort:
    """Give only the authority pairing routine its exclusive serial exchange."""

    def __init__(self, port: Port) -> None:
        self.port = port

    def write(self, data: bytes) -> None:
        self.port.write(data)

    def read(self) -> bytes:
        return self.port.readline(time.monotonic() + TIMEOUT_S)


def installation(manifest: bytes, fw: str, role: str, thing: str) -> dict[str, Any]:
    """Expand an approved maker manifest into an installed read-only description."""
    maker: dict[str, Any] = json.loads(manifest)
    if errors(maker, "manifest.schema.json") or maker.get("actions") or maker.get("nm:compute"):
        raise ValueError("the approved bundle must contain a read-only Pico manifest")
    model = maker["version"]["model"]
    prefix = "nm-picobricks" if role == PLANT else "nm-enviro-plus"
    if not (model.startswith(prefix + "@") or model.startswith(prefix + "-")):
        raise ValueError("the bundle model does not match the installation role")
    installed: dict[str, Any] = {
        "@context": [
            "https://www.w3.org/2022/wot/td/v1.1",
            "https://neuromast.example/ns/v0.5/context.jsonld",
        ],
        "id": thing,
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
            "signer": "gateway:plant-bookcase",
            "manifest": digest(manifest),
            "fw": fw,
        },
        "properties": {
            name: prop
            | {
                "forms": [{"href": name, "op": ["readproperty", "observeproperty"]}],
                "nm:site": {"subject": role},
            }
            for name, prop in maker["properties"].items()
        },
        "actions": {},
    }
    if problems := errors(installed, "installed-description.schema.json"):
        raise ValueError(f"invalid installed description: {problems[0]}")
    return installed


def pair(service: Service, port: Port, approved: dict[str, Any]) -> str:
    """Pair an owner-approved bundle after its probe matches the digests and window."""
    probe = Exchange(port, True).request("describe", {}, "describe.probe_result")
    model = approved["version"]["model"]
    site = approved["nm:site"]
    if (
        probe["paired"]
        or not probe["window_ms"]
        or probe["model"] != model
        or probe["fw"] != site["fw"]
        or probe["manifest"] != site["manifest"]
    ):
        raise ValueError(
            "the unit must be unpaired, in its local window and match the approved bundle"
        )
    thing = service.pair(PairPort(port), model, site["fw"], site["manifest"])
    service.put_thing(approved | {"id": thing})
    return thing


def provision(
    home: Path,
    service: Service,
    devices: list[dict[str, Any]],
    paths: list[str],
    *,
    isolated: bool,
    simulated: bool = False,
) -> None:
    """Issue the two observe-only principals with one shared owner-held quota."""
    for ident in (ORDINARY, RESERVED):
        service.register_route(
            {
                "id": ident,
                "host": "Local bookcase poller",
                "delivery": "poll",
                "liveness": "host_asserted",
                "quota_account": QUOTA,
                "purchase_isolated": isolated,
            }
        )
    table: dict[str, str] = {}
    for principal, token_file in ((PRIMARY, READ_TOKEN), (READER, SECOND_TOKEN)):
        author = principal == PRIMARY
        grant: dict[str, Any] = {
            "id": f"grant:{principal.split(':')[1]}",
            "revision": 1,
            "principal": principal,
            "route": ORDINARY if author else RESERVED,
            "purchase_isolated": isolated and author,
            "liveness": "host_asserted",
            "scopes": ["observe"],
            "subjects": [PLANT, ROOM],
            "purpose": "Read measured bookcase facts and summary notes",
            "attention": {
                "inputs": [],
                "wakes_per_hour": int(author),
                "wakes_per_day": int(author),
                "reserved_per_day": int(author),
                "min_hold_ms": 0,
                "min_cooldown_ms": 0,
                "min_blanking_ms": 0,
                "summary_window_s": 3600,
                "blind_after_s": 600,
                "status_every_s": 86400,
                "routes": [ORDINARY, RESERVED],
                "max_rules": 0,
                "max_expiry_s": 90 * 86400,
                "evidence_policy_max": "summary",
                "evidence_max_bytes": 2048,
                "self_arm": "none",
            },
            "effects": [],
            "expires": iso(service.clock() + 90 * DAY_MS),
        }
        service.put_grant(grant | {"digest": record_digest(grant)})
        path = home / token_file
        if not path.exists():
            private(path, secrets.token_urlsafe(32) + "\n")
        table[token_digest(read_token(path))] = principal
    if not (home / TOKENS).exists():
        private(home / TOKENS, json.dumps(table))
    if not (home / JOURNAL_KEY).exists():
        private(home / JOURNAL_KEY, secrets.token_hex(32) + "\n")
    private(
        home / SETTINGS,
        json.dumps({"devices": devices, "ports": paths, "simulated": simulated}, indent=2) + "\n",
    )


def calibrate(home: Path, service: Service, args: argparse.Namespace) -> dict[str, object]:
    """Commission the paired reference probe under the owner's exclusive local access."""
    settings = json.loads((home / SETTINGS).read_text())
    descriptions = checked_descriptions(settings["devices"])
    thing, plant = next(
        (thing, desc)
        for thing, desc in descriptions.items()
        if desc["nm:site"]["installation"] == PLANT
    )
    paths: list[str] = settings["ports"]
    if not paths or any(not path.startswith("/dev/") for path in paths):
        raise ValueError("configure serial terminal paths under /dev")
    threshold: int | None = getattr(args, "dry_above", None)
    if threshold is not None and not 0 <= threshold < 65535:
        raise ValueError("dry_above must be a calibrated raw ADC count")
    key = bytes.fromhex(read_private(home / JOURNAL_KEY).strip())
    authority = AuthorityClient(InProcess(service))
    with closing(Journal(home / JOURNAL, key, system_clock)) as journal:
        drivers = DriverHost(system_clock)
        setup = Commissioning(journal, drivers, WorldState(journal, system_clock))
        with closing(
            Links(
                drivers,
                {thing: plant},
                authority.link_key,
                lambda: candidates(paths),
                simulated=settings.get("simulated") is True,
            )
        ) as links:
            links.refresh(lambda _: None)
            action = args.command.replace("-", "_")
            with journal.transaction():
                result = setup.calibrate(
                    action, thing, drivers.links[thing], "soil_raw", vars(args)
                )
                if threshold is not None and result.get("committed") is True:
                    journal.append(
                        DRY_PIN, {"above": threshold, "cal": result["cal"]}, key=f"{thing}/soil_raw"
                    )
    return {"action": action, "thing": thing, **result}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commission = commands.add_parser("pair", help="approve one exact Pico bundle and pair its node")
    commission.add_argument("role", choices=(PLANT, ROOM))
    commission.add_argument("port", help="the owner's selected /dev terminal")
    commission.add_argument("bundle", type=Path)
    init = commands.add_parser(
        "init", help="issue observe-only grants and serial discovery settings"
    )
    init.add_argument(
        "--port", action="append", required=True, help="owner-selected /dev path or glob"
    )
    init.add_argument(
        "--purchase-isolated",
        action="store_true",
        help="owner attests the local routes are isolated",
    )
    point = commands.add_parser("calibrate-point", help="collect a fresh reference on the plant")
    point.add_argument("label", choices=LABELS)
    point.add_argument("--repeat", type=int, default=MIN_SAMPLES)
    commit = commands.add_parser("calibrate-commit", help="commit the plant's fitted calibration")
    commit.add_argument("--dry-above", type=int, help="pin the watch to this fit and raw threshold")
    commands.add_parser("probe-replaced", help="void the current plant probe's calibration")
    args = parser.parse_args()
    home = bookcase_home()
    os.umask(0o077)
    home.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive(home):
            provisioning = args.command in {"pair", "init"}
            if (home / SETTINGS).exists() == provisioning:
                raise ValueError(
                    "this bookcase home is already provisioned"
                    if provisioning
                    else "provision this bookcase home before calibrating"
                )
            if not provisioning and not (home / AUTHORITY).is_file():
                raise FileNotFoundError("bookcase authority is unprovisioned")
            service = Service(home / AUTHORITY, system_clock)
            try:
                if args.command == "pair":
                    marker = home / f"{args.role}.thing"
                    if marker.exists():
                        raise FileExistsError("this installation role is already paired")
                    bundle: Path = args.bundle
                    manifest = (bundle / "manifest.json").read_bytes()
                    build = json.loads((bundle / "pico-build.json").read_text())
                    approved = installation(
                        manifest, build["fw"], args.role, "urn:nm:thing:" + "0" * 16
                    )
                    target = Target.parse(f"serial:{args.port}")
                    with open_target(target) as port:
                        thing = pair(service, port, approved)
                    private(marker, thing + "\n")
                    print(f"Installed {args.role} as {thing}")
                elif args.command == "init":
                    devices: list[dict[str, Any]] = []
                    for role in (PLANT, ROOM):
                        thing = (home / f"{role}.thing").read_text().strip()
                        installed = service.thing(thing)
                        if installed is None:
                            raise ValueError(f"authority has no installation for {role}")
                        devices.append(installed)
                    checked_descriptions(devices)
                    if any(not path.startswith("/dev/") for path in args.port):
                        raise ValueError("serial candidates must be under /dev")
                    provision(home, service, devices, args.port, isolated=args.purchase_isolated)
                else:
                    result = calibrate(home, service, args)
                    print(json.dumps(result))
                    if "refused" in result or result.get("committed") is False:
                        raise SystemExit(1)
            finally:
                service.close()
    except (OSError, ValueError, EOFError) as error:
        print(f"bookcase owner: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
