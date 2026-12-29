"""Simulated bookcase acceptance using paired nodes, the journal and two cursor readers."""

import errno
import json
import os
import select
import sqlite3
import subprocess
import sys
from collections.abc import Generator, Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from shlex import quote
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from neuromast.bookcase import serial_worker
from neuromast.bookcase.gateway import HOME_ENV, SETTINGS, Bookcase, checked_descriptions, factory
from neuromast.bookcase.links import Links, ReadSession
from neuromast.bookcase.owner import installation, pair, provision
from neuromast.bookcase.poller import Inbox, Record
from neuromast.bookcase.watch import (
    DRY_HOLD_MS,
    DRY_PIN,
    DRY_RULE,
    GAP_RULE,
    MORNING_RULE,
    ORDINARY,
    PLANT,
    PRIMARY,
    PROBE_MESSAGE,
    PROBE_RULE,
    QUOTA,
    READER,
    RESERVED,
    ROOM,
    SOIL,
)
from neuromast.conformance.transport import Target, open_target
from neuromast.contract.canonical import digest
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.attention import ALLOWANCE, RESERVE
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, StdioPort
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import errors
from neuromast.gateway.times import DAY_MS, iso, parse_iso, system_clock
from neuromast.node.core import Node
from neuromast.sim.port import Clock, Memory
from neuromast.wiring import AUTHORITY, JOURNAL, JOURNAL_KEY, READ_TOKEN, TOKENS

from .rig import Wall

pytestmark = pytest.mark.anyio
FRESH_MS = 60_000  # Scripted sample validity in this fixture, not a hardware measurement.
FW = digest(b"scripted read-only Pico firmware")


class Device:
    def __init__(self, role: str, ref: str, value: int) -> None:
        self.role, self.ref, self.value = role, ref, value
        self.clock = Clock()
        self.connected = True
        self.pending = b""
        self.model = "nm-picobricks-read" if role == PLANT else "nm-enviro-plus"
        self.manifest = json.dumps(
            {
                "title": self.model,
                "version": {"model": f"{self.model}@0.1.0"},
                "properties": {
                    ref: {
                        "type": "integer",
                        "readOnly": True,
                        "nm:type": "measure",
                        "nm:kind": "measured",
                        "nm:fresh": {"period_s": 2, "max_age_s": FRESH_MS / 1000},
                    }
                },
            }
        ).encode()
        self.node = Node(self.manifest, FW, self, self.clock, Memory(), os.urandom)
        self.node.open_window()

    def read(self, name: str) -> tuple[int | None, str | None]:
        assert name == self.ref
        if self.role == PLANT and self.value == 0:
            return None, "open_circuit"
        return self.value, None

    def drive(self, ref: str, output: object) -> None:
        pytest.fail(f"read-only fixture received an action for {ref}")

    def approved(self) -> dict[str, Any]:
        return installation(self.manifest, FW, self.role, "urn:nm:thing:" + "0" * 16)

    def write(self, data: bytes) -> None:
        self.pending += b"".join(self.node.feed(data))

    def readline(self, end: float) -> bytes:
        line, sep, self.pending = self.pending.partition(b"\n")
        if not sep:
            raise TimeoutError("fixture has no reply")
        return line + sep


class Cable:
    def __init__(self, device: Device) -> None:
        self.device = device

    def write(self, data: bytes) -> None:
        if not self.device.connected:
            raise ConnectionError("scripted USB loss")
        self.device.write(data)

    def read(self) -> bytes:
        reply, self.device.pending = self.device.pending, b""
        return reply

    def close(self) -> None:
        self.device.pending = b""


class Shelf:
    def __init__(self, path: Path) -> None:
        self.plant = Device(PLANT, "soil_raw", 24_000)
        self.room = Device(ROOM, "temperature", 19)
        self.paths = {"/dev/test-a": self.plant, "/dev/test-b": self.room}
        self.path = path
        self.wall = Wall(parse_iso("2026-11-25T07:00:00Z"))
        self.service = Service(path / AUTHORITY, self.wall)
        self.authority = AuthorityClient(InProcess(self.service))
        self.plant_id = pair(self.service, self.plant, self.plant.approved())
        self.room_id = pair(self.service, self.room, self.room.approved())
        devices = [self.service.thing(ident) for ident in (self.plant_id, self.room_id)]
        assert all(devices)
        self.descriptions = checked_descriptions([d for d in devices if d is not None])
        provision(
            path, self.service, list(self.descriptions.values()), list(self.paths), isolated=True
        )
        self.dry_cal: str | None = None
        self.restart(initial=True)

    def restart(self, *, initial: bool = False) -> None:
        if not initial:
            self.core.links.close()
            self.core.journal.close()
        links = Links(
            DriverHost(self.wall),
            self.descriptions,
            self.authority.link_key,
            lambda: [path for path, device in self.paths.items() if device.connected],
            lambda path: Cable(self.paths[path]),
            simulated=True,
        )
        key = bytes.fromhex((self.path / JOURNAL_KEY).read_text().strip())
        journal = Journal(self.path / JOURNAL, key, self.wall)
        self.core = Bookcase(journal, links, self.authority, dry_above=26_000, dry_cal=self.dry_cal)
        self.core.tick()

    def advance(self, elapsed: int = 2000) -> None:
        self.wall.ms += elapsed
        for board in (self.plant, self.room):
            board.clock.ms += elapsed
        self.core.tick()

    def close(self) -> None:
        self.stop_gateway()
        self.service.close()

    def stop_gateway(self) -> None:
        self.core.links.close()
        self.core.journal.close()

    def soil(self) -> dict[str, Any]:
        found = self.core.state.latest(f"{PLANT}/soil_raw")
        assert found is not None
        return dict(found)

    async def primary(self, args: Record) -> Record:
        return cast(Record, self.core.observe(PRIMARY, args))

    async def reader(self, args: Record) -> Record:
        return cast(Record, self.core.observe(READER, args))


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[Shelf]:
    with closing(Shelf(tmp_path)) as rig:
        yield rig


@pytest.mark.parametrize("restart", [True, False])
def test_bookcase_stops_projecting_unverified_pins_links_and_watches(
    shelf: Shelf, restart: bool
) -> None:
    source = f"{shelf.plant_id}/soil_raw"
    pin = shelf.core.journal.append(DRY_PIN, {"above": 27_000, "cal": "cal:dry"}, key=source)
    with closing(sqlite3.connect(shelf.path / JOURNAL, isolation_level=None)) as db:
        db.execute("DROP TRIGGER journal_no_update")
        db.execute("UPDATE journal SET body = 'malformed' WHERE rev = ?", (pin.rev,))
    if restart:
        shelf.restart()
        assert shelf.core.watch.dry_above is None
        assert not shelf.core.state.snapshot()
    else:
        shelf.plant.value = 0
        shelf.advance()
    assert shelf.core.journal.quarantined
    assert shelf.core.tick() == []
    assert shelf.core.journal.head() == pin.rev
    assert "Journal verification" in str(shelf.core.describe(PRIMARY, {})["next"])
    with pytest.raises(OSError, match="Journal verification"):
        shelf.core.observe(READER, {"mode": "snapshot"})


@pytest.mark.parametrize("name", [TOKENS, JOURNAL_KEY])
def test_bookcase_refuses_public_secret_files(
    shelf: Shelf, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_candidates(_: Sequence[str]) -> list[str]:
        return []

    monkeypatch.setenv(HOME_ENV, str(shelf.path))
    monkeypatch.setattr("neuromast.bookcase.gateway.candidates", no_candidates)
    path = shelf.path / name
    path.chmod(0o644)
    with pytest.raises(PermissionError) as error, closing(factory()):
        pass
    assert f"chmod 600 {quote(str(path))}" in str(error.value)


async def test_probe_recovery_and_the_missed_occurrence_are_durable(shelf: Shelf) -> None:
    fresh = shelf.soil()
    assert fresh["state"] == "fresh" and fresh["simulated"] is True
    assert shelf.core.scopes(PRIMARY) == shelf.core.scopes(READER) == ["observe"]
    with (
        closing(Inbox(shelf.path / "one.db")) as primary,
        closing(Inbox(shelf.path / "two.db")) as reader,
    ):
        await primary.poll(shelf.primary)
        await reader.poll(shelf.reader)
        shelf.plant.value = 0
        shelf.advance()
        unplugged = shelf.soil()
        assert (unplugged["state"], unplugged["value"], unplugged["why"]) == (
            "unknown",
            None,
            "open_circuit",
        )
        assert unplugged["last_valid"] == {"value": fresh["value"], "observed": fresh["observed"]}
        page = await primary.poll(shelf.primary)
        (notice,) = cast(list[Record], page["notes"])
        assert notice["rule"] == PROBE_RULE and notice["message"] == PROBE_MESSAGE
        assert notice["kind"] == "blind"
        assert shelf.core.journal.last("note", str(notice["id"])) is not None
        shelf.restart()
        assert shelf.soil()["why"] == "open_circuit"
        assert shelf.core.journal.count("occurrence", PROBE_RULE) == 1
        shelf.plant.value = 23_000
        shelf.advance()
        recovered = shelf.soil()
        assert recovered["state"] == "fresh" and recovered["observed"] > unplugged["observed"]
        notes = cast(list[Record], (await reader.poll(shelf.reader))["notes"])
        assert [n for n in notes if n["rule"] == PROBE_RULE] == [notice]
        assert (await reader.poll(shelf.reader))["notes"] == []
    with closing(Inbox(shelf.path / "two.db")) as recovered_reader:
        assert (await recovered_reader.poll(shelf.reader))["notes"] == []
        assert [n for n in recovered_reader.history() if n["rule"] == PROBE_RULE] == [notice]
    changes = await shelf.reader({"mode": "changes", "cursor": "j0"})
    assert not errors(changes, "tools/nm_observe.result.json")
    assert shelf.core.journal.verify()


def test_usb_loss_and_swapped_ports_keep_identity_and_time(shelf: Shelf) -> None:
    original = shelf.soil()
    shelf.plant.connected = False
    shelf.room.connected = False
    shelf.advance()
    missing = shelf.soil()
    assert missing["state"] == "unknown" and missing["why"] == "no_response"
    assert missing["inputs"] == [] and missing["last_valid"]["value"] == original["value"]
    assert all(link.health == "offline" for link in shelf.core.drivers.links.values())
    shelf.restart()
    shelf.paths = {"/dev/test-a": shelf.room, "/dev/test-b": shelf.plant}
    shelf.room.connected = True
    shelf.advance()
    assert (
        shelf.core.drivers.links[shelf.room_id].description["nm:site"]["locator"] == "/dev/test-a"
    )
    assert shelf.core.drivers.links[shelf.plant_id].health == "offline"
    shelf.plant.connected = True
    shelf.advance()
    assert (
        shelf.core.drivers.links[shelf.plant_id].description["nm:site"]["locator"] == "/dev/test-b"
    )
    assert shelf.soil()["producer"] == original["producer"]
    assert shelf.soil()["observed"] > missing["observed"]
    assert shelf.soil()["state"] == "fresh"
    assert shelf.core.journal.count("occurrence", GAP_RULE) == 2


def test_serial_reports_are_projected_before_recovering_read(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    plant, room = shelf.plant, shelf.room
    plant.clock.ms += 500
    plant.value = 0
    plant.pending += b"".join(plant.node.report([plant.ref]))
    plant.value = 25_000
    room.pending += b"".join(room.node.report([room.ref]))
    before = shelf.core.journal.head()
    shelf.advance()

    journal = shelf.core.journal
    (fault,) = journal.entries(before, kinds=("occurrence",), key=PROBE_RULE)
    samples = journal.entries(before, kinds=("fact",), key=f"{PLANT}/soil_raw")
    assert [sample.body["value"] for sample in samples] == [None, 25_000]
    assert samples[0].rev < fault.rev < samples[1].rev
    assert parse_iso(samples[0].body["observed"]) < parse_iso(samples[1].body["observed"])
    assert journal.count("gap") == 0

    # A report later than the reply can be in the same serial read.
    write = plant.write

    def reply_then_report(data: bytes) -> None:
        write(data)
        plant.value = 0
        plant.pending += b"".join(plant.node.report([plant.ref]))

    before = journal.head()
    with monkeypatch.context() as patch:
        patch.setattr(plant, "write", reply_then_report)
        shelf.advance()
    samples = journal.entries(before, kinds=("fact",), key=f"{PLANT}/soil_raw")
    assert [sample.body["value"] for sample in samples] == [25_000, None]
    assert shelf.soil()["why"] == "open_circuit"
    assert journal.count("occurrence", PROBE_RULE) == 2

    # Project later reports even if the next explicit read is not yet due.
    plant.value = 25_000
    plant.pending += b"".join(plant.node.report([plant.ref]))
    shelf.advance(0)
    assert shelf.soil()["value"] == 25_000
    assert journal.count("gap") == 0


def test_discovery_records_usb_move_before_reconnecting(shelf: Shelf) -> None:
    original = shelf.soil()
    before = shelf.core.journal.head()
    shelf.paths["/dev/test-c"] = shelf.paths.pop("/dev/test-a")
    # Discovery runs again before the next scheduled read.
    shelf.advance(500)
    journal = shelf.core.journal
    loss, recovery = journal.entries(before, kinds=("bookcase_link",), key=shelf.plant_id)
    assert loss.body == {"online": False, "reason": "serial_loss"}
    assert recovery.body == {"online": True}
    (gap,) = journal.entries(before, kinds=("occurrence",), key=GAP_RULE)
    missing, fresh = journal.entries(before, kinds=("fact",), key=f"{PLANT}/soil_raw")
    assert missing.rev < gap.rev < fresh.rev < recovery.rev
    assert missing.body["why"] == "no_response"
    assert missing.body["last_valid"]["value"] == original["value"]
    assert fresh.body["producer"] == original["producer"]
    assert parse_iso(fresh.body["observed"]) > parse_iso(original["observed"])
    assert fresh.body["state"] == "fresh"


def test_serial_worker_eof_preserves_the_final_authenticated_report(shelf: Shelf) -> None:
    plant = shelf.plant
    plant.value = 0
    (frame,) = plant.node.report([plant.ref])
    # A scripted worker has finished writing a full report and closed its pipe.
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os, sys; os.write(1, bytes.fromhex(sys.argv[1]))",
            frame.hex(),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    port = StdioPort(process, framed=True)
    path, old_port = shelf.core.links.connected[shelf.plant_id]
    old_port.close()
    shelf.core.links.connected[shelf.plant_id] = path, port
    session = shelf.core.drivers.links[shelf.plant_id].session
    assert isinstance(session, ReadSession)
    session.port = port
    assert process.wait(timeout=5) == 0

    journal = shelf.core.journal
    before = journal.head()
    shelf.advance(0)
    assert shelf.soil()["why"] == "open_circuit"
    (fault,) = journal.entries(before, kinds=("occurrence",), key=PROBE_RULE)
    shelf.advance(0)
    assert shelf.soil()["why"] == "no_response"
    (loss,) = journal.entries(before, kinds=("occurrence",), key=GAP_RULE)
    assert fault.rev < loss.rev


@pytest.mark.parametrize(
    ("unplug", "cause"),
    [
        (b"", "serial port disconnected"),
        (OSError(errno.EIO, "scripted USB I/O error"), "scripted USB I/O error"),
    ],
    ids=["eof", "io-error"],
)
def test_serial_worker_relays_split_reply_then_reports_unplug(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    unplug: bytes | OSError,
    cause: str,
) -> None:
    stdin, serial = 0, 7  # Scripted descriptors only.
    request = b"scripted-request\n"
    output = BytesIO()
    chunks: Iterator[bytes | OSError] = iter([b"scripted-", b"reply\n", unplug])
    pending = iter([stdin, serial, serial, serial])
    closed: list[bool] = []

    @contextmanager
    def open_fake(address: str) -> Generator[int]:
        assert address == "/dev/scripted"
        try:
            yield serial
        finally:
            closed.append(True)

    def ready(
        readers: list[int], writers: list[int], exceptional: list[int], timeout: float | None = None
    ) -> tuple[list[int], list[int], list[int]]:
        return ([next(pending)] if readers else [], writers, [])

    def read(fd: int, count: int) -> bytes:
        if fd == stdin:
            return request
        assert fd == serial
        chunk = next(chunks)
        if chunk != b"scripted-":
            assert output.getvalue().startswith(b"scripted-")
        if isinstance(chunk, OSError):
            raise chunk
        return chunk

    def write(fd: int, data: bytes) -> int:
        assert (fd, data) == (serial, request)
        return len(data)

    monkeypatch.setattr(serial_worker, "open_serial", open_fake)
    monkeypatch.setattr(serial_worker, "os", SimpleNamespace(read=read, write=write))
    monkeypatch.setattr(serial_worker, "select", SimpleNamespace(select=ready))
    monkeypatch.setattr(
        serial_worker,
        "sys",
        SimpleNamespace(
            argv=["serial_worker", "/dev/scripted"],
            stdin=SimpleNamespace(fileno=lambda: stdin),
            stdout=SimpleNamespace(buffer=output),
            stderr=sys.stderr,
        ),
    )
    with pytest.raises(SystemExit) as stopped:
        serial_worker.main()
    assert stopped.value.code == 1
    assert closed == [True]
    assert output.getvalue() == b"scripted-reply\n"
    assert cause in capsys.readouterr().err


def test_discovery_drains_the_old_port_before_recording_a_move(shelf: Shelf) -> None:
    plant = shelf.plant
    plant.value = 0
    plant.pending += b"".join(plant.node.report([plant.ref]))
    plant.value = 25_000
    shelf.paths["/dev/test-c"] = shelf.paths.pop("/dev/test-a")

    journal = shelf.core.journal
    before = journal.head()
    shelf.advance(500)
    fault, loss = journal.entries(before, kinds=("occurrence",))
    assert (fault.key, loss.key) == (PROBE_RULE, GAP_RULE)
    opened, missing, recovered = journal.entries(before, kinds=("fact",), key=f"{PLANT}/soil_raw")
    assert opened.body["why"] == "open_circuit" and missing.body["why"] == "no_response"
    assert opened.rev < fault.rev < missing.rev < loss.rev < recovered.rev
    assert recovered.body["value"] == 25_000 and recovered.body["state"] == "fresh"
    assert journal.count("gap") == 0


async def test_morning_packet_includes_the_detected_sample_sequence_gap(shelf: Shelf) -> None:
    # Generate a periodic room report and deliberately leave it off the simulated wire.
    (discarded,) = shelf.room.node.report([shelf.room.ref])
    assert discarded
    shelf.advance()
    (gap,) = shelf.core.journal.entries(kinds=("gap",))
    assert gap.body["thing"] == shelf.room_id and gap.body["seq"] == gap.body["after"] + 2

    shelf.advance(parse_iso("2026-11-25T08:30:00Z") - shelf.wall.ms)
    # A later detected gap belongs to the next packet, even when this one is read late.
    (discarded,) = shelf.room.node.report([shelf.room.ref])
    assert discarded
    shelf.advance()
    assert shelf.core.journal.count("gap") == 2
    shelf.restart()

    async def read(args: Record) -> Record:
        page = await shelf.reader(args)
        assert not errors(page, "tools/nm_observe.result.json")
        return page

    with closing(Inbox(shelf.path / "sequence.db")) as inbox:
        report = await inbox.morning(read, datetime.fromtimestamp(shelf.wall.ms / 1000, UTC))
    assert report is not None
    assert report["gaps"] == [
        gap.body
        | {
            "subject": ROOM,
            "reason": "sequence_gap",
            "at": iso(gap.at),
            "journal_rev": gap.rev,
            "simulated": True,
        }
    ]


async def test_late_morning_read_keeps_frozen_evidence(shelf: Shelf) -> None:
    def publish(subject: str, ref: str, value: bool | int, unit: str, observed: str) -> None:
        description = {
            "id": f"fixture:{ref}",
            "nm:site": {"installation": subject, "attest": "vouched"},
            "properties": {
                ref: {"nm:kind": "computed", "unit": unit, "nm:fresh": {"max_age_s": 60}}
            },
        }
        ms = parse_iso(observed)
        item = {"n": ref, ("vb" if type(value) is bool else "v"): value}
        sample = {"boot": "fixture", "seq": ms, "pack": [item]}
        shelf.core.state.ingest(description, sample, ms, True)

    morning = "2026-11-25T08:30:00Z"
    lamp_at = "2026-11-25T08:29:59Z"
    yesterday = "2026-11-24T09:00:00Z"
    publish(PLANT, "scored_crossing", 30, "%", yesterday)
    shelf.advance(parse_iso(lamp_at) - shelf.wall.ms)
    publish(ROOM, "lamp_state", True, "1", lamp_at)
    shelf.advance(1000)
    shelf.advance(30 * 60 * 1000)
    later = iso(shelf.wall.ms)
    publish(ROOM, "lamp_state", False, "1", later)
    publish(PLANT, "scored_crossing", 34, "%", later)
    shelf.restart()

    async def read(args: Record) -> Record:
        page = await shelf.primary(args)
        assert not errors(page, "tools/nm_observe.result.json")
        return page

    with closing(Inbox(shelf.path / "late.db")) as inbox:
        report = await inbox.morning(read, datetime.fromtimestamp(shelf.wall.ms / 1000, UTC))
    assert report is not None
    assert report["observed"] == morning
    lamp = cast(list[Record], report["lamp_state"])
    scores = cast(list[Record], report["yesterday_scored_crossing"])
    assert [(f["value"], f["unit"], f["observed"], f["state"]) for f in lamp] == [
        (True, "1", lamp_at, "fresh")
    ]
    assert [(f["value"], f["unit"], f["observed"]) for f in scores] == [(30, "%", yesterday)]


def test_dry_watch_requires_current_probe_calibration(shelf: Shelf) -> None:
    journal = shelf.core.journal
    source = f"{shelf.plant_id}/soil_raw"
    shelf.core.state.calibrate(source, [(28_000, 0), (18_000, 1)])
    shelf.plant.value = 28_000
    for _ in range(DRY_HOLD_MS // FRESH_MS + 1):
        shelf.advance(FRESH_MS)
    assert journal.count("occurrence", DRY_RULE) == 0  # No owner pin yet.


@pytest.mark.parametrize(("offset", "occurrences"), [(0, 1), (1, 0)], ids=["adjacent", "gap"])
def test_dry_hold_continues_with_an_adjacent_fresh_sample_but_resets_after_a_gap(
    shelf: Shelf, offset: int, occurrences: int
) -> None:
    source = f"{shelf.plant_id}/soil_raw"
    shelf.dry_cal = shelf.core.state.calibrate(source, [(28_000, 0), (18_000, 1)])
    shelf.plant.value = 28_000
    shelf.restart()
    shelf.advance(FRESH_MS)
    for _ in range(DRY_HOLD_MS // FRESH_MS):
        previous_deadline = parse_iso(shelf.soil()["valid_until"])
        shelf.advance(previous_deadline - shelf.wall.ms + offset)
        replacement = shelf.core.state.latest(SOIL)
        assert replacement is not None and replacement["state"] == "fresh"
        assert parse_iso(replacement["observed"]) == previous_deadline + offset
    assert shelf.core.journal.count("occurrence", DRY_RULE) == occurrences


def test_probe_replacement_disables_dry_watch_until_recommissioned(shelf: Shelf) -> None:
    journal = shelf.core.journal
    source = f"{shelf.plant_id}/soil_raw"
    shelf.dry_cal = shelf.core.state.calibrate(source, [(28_000, 0), (18_000, 1)])
    shelf.restart()
    journal = shelf.core.journal
    shelf.plant.value = 28_000
    shelf.advance(FRESH_MS)

    # The record written by L2's probe_replaced action.
    journal.append(
        "calibration", {"ref": source, "cal": None, "reason": "probe_replaced"}, key=source
    )
    for _ in range(DRY_HOLD_MS // FRESH_MS + 1):
        shelf.advance(FRESH_MS)
    assert journal.count("occurrence", DRY_RULE) == 0

    replacement = shelf.core.state.calibrate(source, [(29_000, 0), (17_000, 1)])
    for _ in range(DRY_HOLD_MS // FRESH_MS):
        shelf.advance(FRESH_MS)
    assert journal.count("occurrence", DRY_RULE) == 0
    shelf.dry_cal = replacement
    shelf.restart()
    journal = shelf.core.journal
    assert journal.count("occurrence", DRY_RULE) == 0
    for _ in range(DRY_HOLD_MS // FRESH_MS):
        shelf.advance(FRESH_MS)
    assert journal.count("occurrence", DRY_RULE) == 1


async def test_routes_share_pools_and_morning_is_once_per_uk_day(shelf: Shelf) -> None:
    shelf.dry_cal = shelf.core.state.calibrate(
        f"{shelf.plant_id}/soil_raw", [(28_000, 0), (18_000, 1)]
    )
    shelf.restart()
    shelf.plant.value = 28_000
    for _ in range(DRY_HOLD_MS // FRESH_MS + 1):
        shelf.advance(FRESH_MS)
    journal = shelf.core.journal
    ordinary = journal.entries(kinds=(ALLOWANCE,), key=f"quota:{QUOTA}")
    assert [entry.body["route"] for entry in ordinary] == [ORDINARY]
    shelf.plant.value = 0
    shelf.advance()
    reserved = journal.entries(kinds=(RESERVE,), key=f"quota:{QUOTA}")
    assert [entry.body["route"] for entry in reserved] == [RESERVED]
    grant = shelf.core.grant(PRIMARY)
    assert grant is not None
    assert not shelf.core.attention.reserve(grant, RESERVED, ALLOWANCE, "occ:too-many-ordinary")
    assert not shelf.core.attention.reserve(grant, ORDINARY, RESERVE, "occ:too-many-reserved")
    shelf.plant.value = 24_000
    shelf.advance()
    shelf.plant.value = 0
    shelf.advance()
    entries = journal.entries(kinds=("occurrence",), key=PROBE_RULE)
    assert [e.body["state"] for e in entries] == ["fired", "collapsed"]
    collapsed = journal.last("note", entries[-1].body["id"])
    assert collapsed is not None and collapsed.body["note"]["kind"] == "summary"
    assert entries[-1].body["message"] == PROBE_MESSAGE
    assert journal.count("occurrence", DRY_RULE) == 1
    assert journal.count("bookcase_morning") == 0
    shelf.advance(parse_iso("2026-11-25T08:30:00Z") - shelf.wall.ms)
    assert journal.count("bookcase_morning") == 1
    shelf.restart()
    with (
        closing(Inbox(shelf.path / "primary.db")) as one,
        closing(Inbox(shelf.path / "reader.db")) as two,
    ):
        now = datetime.fromtimestamp(shelf.wall.ms / 1000, UTC)
        report = await one.morning(shelf.primary, now)
        assert report == await two.morning(shelf.reader, now)
        assert report is not None
        assert report["lamp_state"] is None and report["yesterday_scored_crossing"] is None
        assert await one.morning(shelf.primary, now) is None
    journal = shelf.core.journal
    assert journal.count("bookcase_morning") == 1
    changes = await shelf.primary({"mode": "changes", "cursor": "j0"})
    notes = cast(list[Record], changes["notes"])
    assert len([n for n in notes if n["rule"] == MORNING_RULE]) == 1
    assert journal.count(ALLOWANCE) == journal.count(RESERVE) == 1
    shelf.advance(DAY_MS)
    assert shelf.core.attention.reserve(grant, RESERVED, ALLOWANCE, "occ:next-day")
    assert shelf.core.attention.reserve(grant, ORDINARY, RESERVE, "occ:next-day-loss")


@contextmanager
def terminal(device: Device) -> Generator[str]:
    """A POSIX PTY carrying the real framed protocol to a simulated Pico node."""
    master, slave = os.openpty()
    done = Event()

    def emulate() -> None:
        while not done.is_set():
            if select.select([master], [], [], 0.05)[0]:
                data = os.read(master, 8192)
                device.clock.ms += 1
                for line in device.node.feed(data):
                    os.write(master, line)

    thread = Thread(target=emulate)
    thread.start()
    try:
        yield os.ttyname(slave)
    finally:
        done.set()
        thread.join()
        os.close(master)
        os.close(slave)


def test_owner_cli_replaces_and_recommissions_the_reference_probe(shelf: Shelf) -> None:
    source = f"{shelf.plant_id}/soil_raw"
    settings_path = shelf.path / SETTINGS
    settings = json.loads(settings_path.read_text())
    settings["simulated"] = True

    def owner(*args: str, status: int = 0) -> Record:
        run = subprocess.run(
            [sys.executable, "-m", "neuromast.bookcase.owner", *args],
            capture_output=True,
            text=True,
            timeout=20,
            env=os.environ | {HOME_ENV: str(shelf.path)},
        )
        assert run.returncode == status, run.stderr or run.stdout
        return json.loads(run.stdout)

    def collect(dry: int, moist: int) -> Record:
        shelf.plant.value = dry
        assert owner("calibrate-point", "dry")["samples"] == [dry, dry]
        shelf.plant.value = moist
        assert owner("calibrate-point", "moist")["samples"] == [moist, moist]
        return owner("calibrate-commit", "--dry-above", "26000")

    def run_dry_hold() -> None:
        shelf.plant.value = 30_000
        for _ in range(DRY_HOLD_MS // FRESH_MS + 1):
            shelf.advance(FRESH_MS)

    with terminal(shelf.plant) as plant_tty:
        settings_path.write_text(json.dumps(settings | {"ports": [plant_tty]}))
        shelf.stop_gateway()
        first = collect(28_000, 18_000)
        shelf.restart(initial=True)
        assert first["thing"] == shelf.plant_id and first["committed"] is True
        assert shelf.core.watch.dry_cal == shelf.core.state.calibration(source) == first["cal"]
        run_dry_hold()
        assert shelf.core.journal.count("occurrence", DRY_RULE) == 1

        shelf.stop_gateway()
        try:
            # The owner can void the fit while the probe's serial node is unavailable.
            settings_path.write_text(json.dumps(settings | {"ports": ["/dev/nm-test-missing"]}))
            assert owner("probe-replaced")["voided_cal"] == first["cal"]
            assert owner("calibrate-commit", "--dry-above", "26000", status=1)["committed"] is False
        finally:
            settings_path.write_text(json.dumps(settings | {"ports": [plant_tty]}))
            shelf.restart(initial=True)
        assert shelf.core.state.calibration(source) is None
        run_dry_hold()
        assert shelf.core.journal.count("occurrence", DRY_RULE) == 1

        shelf.stop_gateway()
        try:
            result = collect(29_000, 17_000)
        finally:
            shelf.restart(initial=True)
        second = result["cal"]
        assert second != first["cal"] and shelf.core.watch.dry_cal == second
        pin = shelf.core.journal.last(DRY_PIN, source)
        assert pin is not None and pin.body == {"above": 26_000, "cal": second}
        shelf.plant.value = 30_000
        for _ in range(DRY_HOLD_MS // FRESH_MS):
            shelf.advance(FRESH_MS)
        assert shelf.core.journal.count("occurrence", DRY_RULE) == 1
        shelf.advance(FRESH_MS)
        assert shelf.core.journal.count("occurrence", DRY_RULE) == 2


async def test_existing_cli_serves_two_ptys_with_only_read_tools(tmp_path: Path) -> None:
    plant, room = Device(PLANT, "soil_raw", 24_000), Device(ROOM, "temperature", 19)
    with terminal(plant) as plant_tty, terminal(room) as room_tty:
        with closing(Service(tmp_path / AUTHORITY, system_clock)) as service:
            devices: list[dict[str, Any]] = []
            for node, path in ((plant, plant_tty), (room, room_tty)):
                with open_target(Target.parse(f"serial:{path}")) as port:
                    thing = pair(service, port, node.approved())
                installed = service.thing(thing)
                assert installed is not None
                devices.append(installed)
            provision(
                tmp_path, service, devices, [plant_tty, room_tty], isolated=False, simulated=True
            )
        command = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "neuromast.cli",
                "serve",
                "--gateway",
                "neuromast.bookcase.gateway:factory",
                "--no-channel",
                "--token-file",
                str(tmp_path / READ_TOKEN),
            ],
            env={HOME_ENV: str(tmp_path)},
        )
        async with Client(command) as client:
            tools = await client.list_tools()
            assert [tool.name for tool in tools.tools] == ["nm_describe", "nm_observe"]
            response = await client.call_tool("nm_observe", {"mode": "snapshot"})
            assert not response.is_error
            facts = cast(list[dict[str, Any]], (response.structured_content or {})["facts"])
            assert all(fact["simulated"] for fact in facts)
            assert {(f["subject"], f["state"]) for f in facts} == {
                (PLANT, "fresh"),
                (ROOM, "fresh"),
            }
