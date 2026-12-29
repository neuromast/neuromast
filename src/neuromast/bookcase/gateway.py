"""Read-only factory for `neuromast serve --gateway neuromast.bookcase.gateway:factory`."""

import contextlib
import fcntl
import json
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any, cast

from neuromast.contract.messages import Result
from neuromast.gateway import AuthorityClient, ChildProcess, DriverHost, Journal
from neuromast.gateway import Gateway as Core
from neuromast.gateway.driver_host import Link
from neuromast.gateway.records import Grant, Note, errors
from neuromast.gateway.times import system_clock
from neuromast.mcp.seam import NoteKind, NotePage
from neuromast.wiring import AUTHORITY, JOURNAL, JOURNAL_KEY, TOKENS, Local, Opened, read_private

from .links import Links, ReadSession, candidates
from .watch import DRY_PIN, ORDINARY, PLANT, PRIMARY, QUOTA, READER, RESERVED, ROOM, Watch

HOME_ENV = "NEUROMAST_BOOKCASE_HOME"
SETTINGS = "bookcase.json"


def bookcase_home() -> Path:
    return Path(os.environ.get(HOME_ENV, Path.home() / ".neuromast" / "plant-bookcase"))


@contextlib.contextmanager
def exclusive(home: Path) -> Generator[None]:
    """Only one gateway or owner commissioning process can hold a bookcase home."""
    fd = os.open(home / "gateway.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError("the bookcase home already has a gateway or owner process") from None
        yield
    finally:
        os.close(fd)


def checked_descriptions(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Accept exactly two schema-valid, read-only measured installations with distinct roles."""
    if len(items) != 2:
        raise ValueError("install one reference pot and one room node")
    descriptions: dict[str, dict[str, Any]] = {}
    roles: set[str] = set()
    for item in items:
        if errors(item, "installed-description.schema.json"):
            raise ValueError("invalid bookcase installed description")
        site = item["nm:site"]
        role = site["installation"]
        props = item.get("properties", {})
        if (
            site["binding"] != "serial/nm05"
            or site["attest"] != "vouched"
            or not site.get("manifest")
            or not site.get("fw")
            or role not in {PLANT, ROOM}
            or role in roles
            or item["id"] in descriptions
            or item.get("actions")
            or not props
            or any(
                prop.get("nm:kind") != "measured"
                or prop.get("nm:type") not in {"measure", "state"}
                or prop.get("readOnly") is not True
                or prop.get("nm:site", {}).get("subject", role) != role
                for prop in props.values()
            )
            or (role == PLANT and "soil_raw" not in props)
            or (role == ROOM and "temperature" not in props)
        ):
            raise ValueError("bookcase installs only the measured, read-only serial profiles")
        roles.add(role)
        descriptions[item["id"]] = item | {"actions": {}}
    return descriptions


class Bookcase(Core):
    """Read through the normal driver host and project explicit observation gaps."""

    def __init__(
        self,
        journal: Journal,
        links: Links,
        authority: AuthorityClient,
        dry_above: int | None,
        dry_cal: str | None = None,
    ) -> None:
        super().__init__(
            journal, links.drivers, authority, links.drivers.clock, site="plant-bookcase"
        )
        self.links = links
        plant = next(
            thing
            for thing, item in links.descriptions.items()
            if item["nm:site"]["installation"] == PLANT
        )
        source = f"{plant}/soil_raw"
        if journal.quarantined:
            self.watch = Watch(self, source, None, None)
            return  # even the calibration pin and last link status are untrusted
        pin = journal.last(DRY_PIN, source)
        if pin is not None:
            dry_above, dry_cal = pin.body["above"], pin.body["cal"]
        self.watch = Watch(self, source, dry_above, dry_cal)
        for thing in links.descriptions:
            link = journal.last("bookcase_link", thing)
            if link is None or link.body["online"]:
                self._gap(thing, "gateway_restart" if link else "awaiting_read", wake=False)

    def grant(self, principal: str) -> Grant | None:
        grant = super().grant(principal) if principal in {PRIMARY, READER} else None
        if grant is None or set(grant["scopes"]) != {"observe"} or grant["effects"]:
            return None
        attention = grant["attention"]
        if (
            set(attention["routes"]) - {ORDINARY, RESERVED}
            or set(grant["subjects"]) - {PLANT, ROOM}
            or attention["wakes_per_day"] > 1
            or attention["reserved_per_day"] > 1
            or not all(
                (route := self.attention.route(ident)) is not None
                and route["quota_account"] == QUOTA
                and route["delivery"] == "poll"
                for ident in attention["routes"]
            )
        ):
            return None
        return grant

    def _gap(self, thing: str, reason: str, *, wake: bool) -> None:
        link = self.drivers.links[thing]
        subject = link.description["nm:site"]["installation"]
        with self.journal.transaction():
            self.state.link_unavailable(link.description, link.simulated)
            self.journal.append("bookcase_link", {"online": False, "reason": reason}, key=thing)
            if reason != "awaiting_read":
                self.watch.gap(subject, reason, wake=wake)

    def _serial_loss(self, thing: str) -> None:
        link = self.drivers.links[thing]
        if isinstance(link.session, ReadSession):
            with contextlib.suppress(OSError):
                link.session.collect_reports()
            self._ingest(thing, link, None)
        self._read_at.pop(thing, None)
        previous = self.journal.last("bookcase_link", thing)
        if previous is not None and previous.body["online"]:
            self._gap(thing, "serial_loss", wake=True)
            self.watch.tick()

    def tick(self) -> list[Note]:
        if not self.journal.check():
            return []
        self.links.refresh(self._serial_loss)
        notes = super().tick()
        for thing in list(self.links.connected):
            if self.drivers.links[thing].health != "ok":
                self._serial_loss(thing)
                self.links.drop(thing)
        self.watch.tick()
        self.watch.morning()
        return notes

    def _ingest(self, thing: str, link: Link, reply: object) -> None:
        session = link.session
        if not isinstance(session, ReadSession):
            return
        # The serial exchange collects unsolicited frames on the way to the read reply.
        samples = [report.params for report in session.take_reports()]
        if isinstance(reply, Result):
            samples.append(reply.result)
        ordered = sorted(
            (
                sample
                for sample in samples
                if not errors(sample, "methods.schema.json", "samples")
                and session.sample_refs(sample)
            ),
            key=lambda sample: cast(int, sample["seq"]),
        )
        # On this read-only sensor link, a sampled response to our own
        # read cannot be later than its receipt. If the node runs fast,
        # move the whole batch earlier together, preserving queued reports'
        # ages. A notification alone must never retime the session.
        if (
            isinstance(reply, Result)
            and reply.id != 0
            and reply.result in ordered
            and cast(int, reply.result["seq"]) > session.sample_seq
        ):
            self.drivers.sample_ms(thing, cast(int, reply.result["tick"]), solicited=True)
        for sample in ordered:
            seq = cast(int, sample["seq"])
            if seq <= session.sample_seq:
                continue
            observed = self.drivers.sample_ms(thing, cast(int, sample["tick"]))
            with self.journal.transaction():
                self.state.ingest(link.description, sample, observed, link.simulated)
                previous = self.journal.last("bookcase_link", thing)
                if previous is not None and not previous.body["online"]:
                    self.journal.append("bookcase_link", {"online": True}, key=thing)
                self.watch.tick()
            session.sample_seq = seq


class PollOnly(Local):
    """Use `nm_observe changes` for bookcase notes, even if a client enables channels."""

    async def notes(
        self,
        principal: str,
        cursor: str | None,
        kinds: frozenset[NoteKind],
        objective: str | None,
        limit: int,
        max_age_ms: int | None,
    ) -> NotePage:
        rev = await self.call(lambda core: core.journal.head() if core.journal.check() else 0)
        return NotePage([], f"j{rev}")


def _open(home: Path, settings: dict[str, Any]) -> Opened:
    descriptions = checked_descriptions(settings["devices"])
    patterns: list[str] = settings["ports"]
    dry_above: int | None = settings.get("dry_above")
    dry_cal: object = settings.get("dry_cal")
    if not patterns or any(not pattern.startswith("/dev/") for pattern in patterns):
        raise ValueError("configure serial terminal paths under /dev")
    if dry_above is not None and (type(dry_above) is not int or not 0 <= dry_above < 65535):
        raise ValueError("dry_above must be a calibrated raw ADC count")
    if dry_cal is not None and (not isinstance(dry_cal, str) or not dry_cal.startswith("cal:")):
        raise ValueError("dry_cal must name the committed soil calibration")
    with contextlib.ExitStack() as stack:
        stack.enter_context(exclusive(home))
        if not (home / AUTHORITY).is_file():
            raise FileNotFoundError("bookcase authority is unprovisioned")
        key = bytes.fromhex(read_private(home / JOURNAL_KEY).strip())
        service = ChildProcess(home / AUTHORITY)
        stack.callback(service.close)
        authority = AuthorityClient(service)
        journal = Journal(home / JOURNAL, key, system_clock)
        stack.callback(journal.close)
        links = Links(
            DriverHost(system_clock),
            descriptions,
            authority.link_key,
            lambda: candidates(patterns),
            simulated=settings.get("simulated") is True,
        )
        stack.callback(links.close)
        core = Bookcase(journal, links, authority, dry_above, dry_cal)
        core.tick()
        close = stack.pop_all().close
    return core, close


def factory() -> Local:
    """Start the owner-provisioned bookcase gateway. A missing device stays visible as unknown."""
    home = bookcase_home()
    settings = json.loads((home / SETTINGS).read_text())
    tokens: dict[str, str] = json.loads(read_private(home / TOKENS))
    return PollOnly(lambda: _open(home, settings), tokens)
