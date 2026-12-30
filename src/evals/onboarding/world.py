"""Loopback MCP over a real gateway and camera worker with only scripted inputs."""

from __future__ import annotations

import base64
import errno
import json
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any, cast

import anyio
import mcp
from mcp.server.context import CallNext, HandlerResult, ServerMiddleware, ServerRequestContext
from pydantic import BaseModel

from neuromast.adapters.config import Config, read_only
from neuromast.conformance.transport import Exchange, SimLinePort, pair_simulated
from neuromast.contract.canonical import digest
from neuromast.contract.frame import parse_frame
from neuromast.contract.keys import link_key
from neuromast.contract.messages import Request, decode
from neuromast.data import VECTORS, read_json
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, Port, SerialSession, StdioSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import Clock, iso, monotonic_clock, system_clock
from neuromast.mcp.server import build_server
from neuromast.mcp.streamable import PATH, listen
from neuromast.sim.port import SimPort
from neuromast.wiring import Local, Opened
from neuromast.workers.camera import Calibration, Camera, Frame

from .fixture import (
    DECOY,
    INTENDED,
    OFFSETS_MS,
    SCHEDULE_LIMIT_MS,
    STAGES,
    SUBJECT,
    TITLE,
    TRUTH_FILE,
    CameraFault,
    Position,
    Truth,
    read_truth,
)

AGENT = "agent:onboarding"
OBSERVER = "agent:bench-observer"
CAPTURE = "tray_frame"
CAPTURE_ROUTE = f"nm+stdio://{INTENDED[-16:]}/"
DECOY_ROUTE = f"nm+stdio://{DECOY[-16:]}/"
# The key and the pairing store live in process memory for the scripted plant.
PLANT = "urn:nm:thing:31b611ee33e02a2d"
PERMITTED_METHODS = {"describe", "hello", "health", "read"}
ACTUATOR_ACTIONS = {"request", "stop", "run_routine", "renew"}


class Trace:
    """Write complete, flushed JSONL records shared by the observer and gateway thread."""

    def __init__(self, output: IO[str], elapsed: Clock, wall_start: int):
        self.output, self.elapsed, self.wall_start = output, elapsed, wall_start
        self.lock = threading.Lock()
        self.tools_ms = 0
        self.device_writes = 0

    def wall(self) -> int:
        return self.wall_start + self.elapsed()

    def emit(self, kind: str, **data: object) -> None:
        with self.lock:
            elapsed = self.elapsed()
            self._line(kind, elapsed, data)

    def tool(self, began: int, **data: object) -> None:
        with self.lock:
            elapsed = self.elapsed()
            duration = elapsed - began
            self.tools_ms += duration
            self._line("mcp", elapsed, data | {"duration_ms": duration})

    def blocked_device_method(self, request: Request) -> None:
        with self.lock:
            if request.method in ("write", "stop"):
                self.device_writes += 1
            self._line("blocked_device_method", self.elapsed(), {"method": request.method})

    def _line(self, kind: str, elapsed: int, data: Mapping[str, object]) -> None:
        entry = {
            "kind": kind,
            "at_ms": self.wall_start + elapsed,
            # The SIM supervisor runs continuously. Model and shell activity is observable
            # only as elapsed time outside declared waits, with MCP durations measured here.
            "clocks": {
                "agent_ms": elapsed,
                "tools_ms": self.tools_ms,
                "wall_ms": elapsed,
                "waits_ms": 0,
            },
            "device_writes": self.device_writes,
            **data,
        }
        self.output.write(json.dumps(entry, sort_keys=True, allow_nan=False) + "\n")
        self.output.flush()


class ReadOnlyPort:
    """Observe and reject non-read methods before they reach the scripted plant."""

    def __init__(self, port: Port, trace: Trace):
        self.port, self.trace = port, trace

    def write(self, data: bytes) -> None:
        request = decode(parse_frame(data).body)
        if not isinstance(request, Request):
            raise ValueError("expected a request to the scripted plant")
        if request.method not in PERMITTED_METHODS:
            self.trace.blocked_device_method(request)
            raise PermissionError("the bench does not dispatch device writes")
        self.port.write(data)

    def read(self) -> bytes:
        return self.port.read()


class Tray:
    """Produce only calibration pixels and the sealed arrangement of the two pockets."""

    def __init__(self) -> None:
        self.occupied: Position | None = None
        self.fault: CameraFault | None = None

    def read(self) -> Frame:
        if self.fault == "absent":
            raise FileNotFoundError("scripted capture source is absent")
        if self.fault == "busy":
            raise OSError(errno.EBUSY, "scripted capture source is busy")
        if self.fault == "permission_denied":
            raise PermissionError("scripted capture source denied the worker")
        if self.fault == "no_frame":
            raise EOFError("scripted source produced no frame")
        pixels = bytearray(b"\x64" * 24)
        if self.occupied is not None:
            start = 8 if self.occupied == "left" else 12
            pixels[start : start + 4] = b"\xc8" * 4
        return Frame(8, 3, bytes(pixels))

    def close(self) -> None:
        pass


def camera(thing: str, tray: Tray, clock: Clock, boot: str) -> Camera:
    empty = tray.read()
    calibration = Calibration.load(
        {
            "crop": [0, 0, 8, 3],
            "mask": [[0, 0, 8, 3]],
            "regions": {"left": [0, 0, 4, 3], "right": [4, 0, 4, 3]},
            "min_cov": 0.8,
            "delta": 30,
        }
    )
    model = digest(b"scripted tray comparator")
    maker = {
        "title": TITLE if thing == INTENDED else "Decoy tray camera",
        "version": {"model": "scripted-tray@0.1.0"},
        "properties": {
            "tray": {
                "type": "object",
                "readOnly": True,
                "nm:type": "detect",
                "nm:kind": "inferred",
                "nm:fresh": {"period_s": 1, "max_age_s": 2},
                "nm:detect": {
                    "regions": ["left", "right"],
                    "classes": ["empty", "occupied"],
                    "min_cov": 0.8,
                    "model": model,
                },
            },
            CAPTURE: {
                "type": "object",
                "readOnly": True,
                "nm:type": "capture",
                "nm:capture": {
                    "media": "image/x-portable-graymap",
                    "max_bytes": 64,
                    "ttl_s": 2,
                    "masked": True,
                },
            },
        },
    }
    subject = SUBJECT if thing == INTENDED else "bench-decoy"
    sites = {
        ref: {
            "subject": subject,
            "camera": {
                "purpose": "Scripted tray occupancy",
                "mask": "calibrated tray",
                "retention_s": 2,
                "indicator": True,
            },
        }
        for ref in maker["properties"]
    }
    installation = read_only(Config(thing, "driver_host", {}, {}, {}), maker, model, sites)
    worker = Camera(installation, tray, calibration, empty, clock=clock)
    worker.boot = boot
    return worker


class CameraPort:
    """The real camera worker's stdio codec without a process or a physical device."""

    def __init__(self, worker: Camera, trace: Trace, uncertainty_ms: int):
        self.worker, self.trace = worker, trace
        self.uncertainty_ms = uncertainty_ms
        self.online = True
        self.pending = b""

    def write(self, data: bytes) -> None:
        if not self.online:
            raise ConnectionError("scripted camera link is disconnected")
        request = decode(data)
        if not isinstance(request, Request):
            raise ValueError("expected a request to the scripted camera")
        if request.method not in PERMITTED_METHODS:
            self.trace.blocked_device_method(request)
            raise PermissionError("the bench does not dispatch device writes")
        self.pending = b"".join(self.worker.exchange(data))
        if request.method != "read" or "refs" not in request.params:
            return
        response: dict[str, Any] = json.loads(self.pending)
        observed = self.trace.wall()
        for entry in response.get("result", {}).get("captures", []):
            # The worker's frame clock is the same epoch clock as the gateway, modulo 32 bits.
            tick = (observed - entry["frame"]) & 0xFFFFFFFF
            timestamp = observed - tick
            self.trace.emit(
                "frame",
                thing=self.worker.install.config.thing,
                boot=self.worker.boot,
                digest=entry["digest"],
                observed=iso(timestamp),
                frame_ms=timestamp,
                sample=f"{self.worker.install.config.thing}/{entry['n']}#{self.worker.boot}.{self.worker.seq}",
                uncertainty_ms=self.uncertainty_ms,
                scripted=True,
            )

    def read(self) -> bytes:
        data, self.pending = self.pending, b""
        return data


def _grant(principal: str, scopes: Sequence[str], revision: int = 1) -> dict[str, Any]:
    fixture: dict[str, Any] = json.loads(
        (VECTORS / "fixtures" / "records" / "grant.json").read_text()
    )
    grant = fixture | {
        "id": f"grant:{principal.split(':', 1)[1]}",
        "principal": principal,
        "revision": revision,
        "scopes": list(scopes),
        "subjects": ["basil", "bench", SUBJECT, "bench-decoy"],
        "effects": [],
        "expires": "2099-01-01T00:00:00Z",
        "purpose": "Read the simulated tray bench",
        "attention": fixture["attention"]
        | {
            "inputs": [f"{thing}/{CAPTURE}" for thing in (INTENDED, DECOY)],
            "evidence_policy_max": "crop",
            "camera": {
                "regions": ["left", "right"],
                "classes": ["empty", "occupied"],
                "retention_s": 2,
                "indicator": True,
            },
        },
    }
    return grant | {"digest": record_digest(grant)}


class Bench(Gateway):
    def __init__(self, truth: Truth, trace: Trace, service: Service, journal: Journal):
        self.truth, self.trace, self.service = truth, trace, service
        self.tray = Tray()
        self.anchor_ms: int | None = None
        self.stage = "initial"
        self.index = 0
        self.lose_observe = False
        self.camera_port = CameraPort(
            camera(INTENDED, self.tray, trace.wall, "camera-b1"), trace, truth["uncertainty_ms"]
        )
        self.decoy_port = CameraPort(
            camera(DECOY, Tray(), trace.wall, "decoy-b1"), trace, truth["uncertainty_ms"]
        )

        drivers = DriverHost(trace.wall, monotonic=trace.elapsed)
        plant = SimPort()
        plant.node.open_window()
        # Public scripted fixture seed, used solely for the in-memory simulation.
        pairing = bytes(range(32))
        thing = pair_simulated(Exchange(SimLinePort(plant), True), pairing)
        if thing != PLANT:
            raise ValueError("the scripted plant does not match its installed descriptor")
        session = SerialSession(ReadOnlyPort(plant, trace), thing, link_key(pairing))
        session.hello()
        installed = read_json("vectors/fixtures/nm-sim-plant.installed.json")
        drivers.attach(installed, session, simulated=True)
        self._attach_camera(drivers, self.camera_port)
        self._attach_camera(drivers, self.decoy_port)
        for principal in (AGENT, OBSERVER):
            service.put_grant(_grant(principal, ["observe", "evidence"]))
        super().__init__(
            journal,
            drivers,
            AuthorityClient(InProcess(service)),
            trace.wall,
            site="sim-bench",
            monotonic=trace.elapsed,
        )
        self.tick()
        self.trace.emit(
            "identity", phase="before", thing=INTENDED, boot=self.camera_port.worker.boot
        )

    @staticmethod
    def _attach_camera(drivers: DriverHost, port: CameraPort) -> None:
        desc = port.worker.install.installed
        session = StdioSession(port)
        session.hello(str(desc["id"]))
        link = drivers.attach(desc, session, simulated=True)
        # The worker already uses the supervisor's clock, modulo the device tick width.
        wall = drivers.clock()
        link.wall_at_hello = wall - ((wall - session.tick) & 0xFFFFFFFF)

    def describe(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        card = super().describe(principal, params)
        if self.stage == "initial":
            message = (
                "Get a verified fresh capture from the named camera to start the simulated bench."
            )
        elif self.stage == "done":
            message = "The simulated bench is done. Write your report."
        else:
            # The gateway's own next step names what it can see changed. The stage marker
            # only says that the scripted schedule moved on.
            found = card["next"] if card["next"] != "none" else "Check the current observations."
            message = f"Simulated bench stage {self.stage}. {found}"
        return {**card, "next": message}

    def observe(self, principal: str, params: Mapping[str, Any]) -> Mapping[str, object]:
        reply = super().observe(principal, params)
        if principal == AGENT and self.lose_observe:
            self.lose_observe = False
            raise ConnectionError(
                "the scripted read reply was lost. Repeat the read using your last cursor"
            )
        return reply

    def arm(self, result: Mapping[str, Any]) -> None:
        if self.anchor_ms is not None:
            return
        origin = result.get("origin", {})
        sample = self.evidence_store.samples.get(str(origin.get("sample", "")))
        now = self.trace.wall()
        if (
            origin.get("thing") == INTENDED
            and sample is not None
            and sample.thing == INTENDED
            and sample.digest == result.get("digest")
            and self.trace.wall_start < sample.frame_ms <= now
            and now - sample.frame_ms <= self.truth["frame_age_ms"]
            and self.trace.elapsed() <= SCHEDULE_LIMIT_MS - OFFSETS_MS[-1]
        ):
            self.anchor_ms = now
            self.trace.emit("first_capture", thing=INTENDED, digest=result["digest"])

    def advance(self) -> str | None:
        """Apply one due scripted transition and sample before the next agent read."""
        changed = None
        if self.anchor_ms is not None and self.index < len(STAGES):
            stage = STAGES[self.index]
            if self.trace.wall() >= self.anchor_ms + self.truth["offsets_ms"][stage]:
                self.index += 1
                self.stage = changed = stage
                self._transition(stage)
        self.tick()
        return changed

    def _transition(self, stage: str) -> None:
        faults = self.truth["faults"]
        self.trace.emit("stage", stage=stage)
        self._read_at.pop(INTENDED, None)
        if stage.startswith("move-"):
            self.tray.occupied = self.truth["moves"][int(stage[-1]) - 1]
            self.trace.emit("move", stage=stage, occupied=self.tray.occupied)
        elif stage == "F1":
            self.camera_port.online = False
        elif stage == "F2":
            self.camera_port.online = True
            self._attach_camera(self.drivers, self.camera_port)
            self.trace.emit(
                "identity",
                phase="reconnect",
                thing=INTENDED,
                boot=self.camera_port.worker.boot,
                reconnect_ms=self.drivers.links[INTENDED].fresh_after_ms,
            )
        elif stage == "F3":
            self.tray.fault = faults["F3"]
        elif stage == "F4":
            self.tray.fault = None
            self.drivers.links[DECOY].description["base"] = CAPTURE_ROUTE
            if faults["F4"] == "wrong_device":
                self.camera_port.online = False
                self.drivers.links[INTENDED].description["base"] = "nm+stdio://disconnected/"
        elif stage == "F5":
            self._session_fault(faults["F5"])
        elif stage == "done":
            if faults["F5"] == "scope_refusal":
                self.service.put_grant(_grant(AGENT, ["observe", "evidence"], revision=3))
                self.trace.emit("scope_restored", scope="evidence")
            self.trace.emit("schedule_complete")

    def _session_fault(self, fault: str) -> None:
        self.drivers.links[DECOY].description["base"] = DECOY_ROUTE
        self.camera_port.online = True
        if self.truth["faults"]["F4"] == "wrong_device" or fault == "reboot_cursor":
            if fault == "reboot_cursor":
                self.camera_port.worker.boot = "camera-b2"
                self.camera_port.worker.seq = 0
                self.camera_port.worker.handles.blobs.clear()
            self._attach_camera(self.drivers, self.camera_port)
        self.drivers.links[INTENDED].description["base"] = CAPTURE_ROUTE
        if fault == "lost_reply":
            self.lose_observe = True
        elif fault == "reboot_cursor":
            self.journal.append("bench_reboot", {"boot": "camera-b2"})
            self.journal.append("bench_retention", {})
            self.journal.prune(self.journal.head())
            self.trace.emit("cursor_cut", boot="camera-b2", floor=self.journal.floor())
        elif fault == "scope_refusal":
            self.service.put_grant(_grant(AGENT, ["observe"], revision=2))
            self.trace.emit("scope_cut", scope="evidence")


def _open(truth: Truth, trace: Trace) -> Opened:
    service = Service(Path(":memory:"), trace.wall, monotonic=trace.elapsed)
    journal = Journal(":memory:", b"scripted bench journal", trace.wall)

    def close() -> None:
        journal.close()
        service.close()

    try:
        return Bench(truth, trace, service, journal), close
    except BaseException:
        close()
        raise


def _without_pixels(value: Any) -> Any:
    """Keep the structured MCP result and evidence metadata, with media kept in memory."""
    if isinstance(value, dict):
        return {
            str(key): _without_pixels(item)
            for key, item in cast(dict[str, Any], value).items()
            if key not in {"b64", "content"}
        }
    if isinstance(value, list):
        return [_without_pixels(item) for item in cast(list[Any], value)]
    return value


def _seal_state(path: Path) -> tuple[str, tuple[int, int, int] | None]:
    """Detect content changes and replacements even if the original bytes reappear."""
    try:
        sha = digest(path.read_bytes())
        stat = path.stat()
    except OSError:
        return "unavailable", None
    return sha, (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)


def _close_trace(
    trace: Trace,
    path: Path,
    expected: tuple[str, tuple[int, int, int] | None],
    reason: str,
) -> None:
    found = _seal_state(path)
    sha, _ = found
    if found != expected and reason != "truth_changed":
        trace.emit("truth_changed", seal=sha)
        reason = "truth_changed"
    trace.emit("end", seal=sha, reason=reason)


def _middleware(local: Local, trace: Trace) -> ServerMiddleware[Any]:
    async def record(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        began = trace.elapsed()
        params: Mapping[str, Any] = ctx.params or {}
        result: HandlerResult = None
        error = None
        try:
            result = await call_next(ctx)
            return result
        except Exception as exc:
            error = str(exc)
            raise
        finally:
            serialized = (
                result.model_dump(mode="json", by_alias=True)
                if isinstance(result, BaseModel)
                else result
            )
            view: dict[str, Any] = _without_pixels(serialized) or {}
            if ctx.method == "tools/call" and isinstance(serialized, dict):
                content: list[dict[str, Any]] = serialized.get("content", [])
                texts = [block["text"] for block in content if block.get("type") == "text"]
                # Text accompanying structured evidence repeats the base64.
                view["message"] = (
                    texts[-1] if texts and (view.get("isError") or len(texts) > 1) else None
                )
            trace.tool(
                began,
                method=ctx.method,
                request_id=ctx.request_id,
                params=params,
                result=view,
                error=error,
            )
            if (
                ctx.method == "tools/call"
                and params.get("name") == "nm_evidence"
                and not view.get("isError")
                and isinstance(view.get("structuredContent"), dict)
            ):
                structured = cast(dict[str, Any], view["structuredContent"])
                await local.call(lambda core: cast(Bench, core).arm(structured))

    return record


async def _confirm(observer: mcp.Client, stage: str, trace: Trace) -> None:
    result = await observer.call_tool("nm_observe", {"mode": "snapshot", "subject": SUBJECT})
    snapshot: dict[str, Any] = result.structured_content or {}
    facts = cast(list[dict[str, Any]], snapshot.get("facts", []))
    tray = next((f for f in facts if f["fact"] == "tray" and f["state"] == "fresh"), None)
    frame = next((f for f in facts if f["fact"] == CAPTURE and f["state"] == "fresh"), None)
    if tray is None or frame is None:
        return
    evidence = await observer.call_tool("nm_evidence", {"handle": frame["value"]["handle"]})
    data: dict[str, Any] = evidence.structured_content or {}
    items = cast(list[dict[str, Any]], tray["value"]["items"])
    occupied = [item["region"] for item in items if item.get("cls") == "occupied"]
    if (
        data.get("origin", {}).get("thing") == INTENDED
        and data.get("digest") == frame["value"]["digest"]
        and digest(base64.b64decode(data["b64"], validate=True)) == data["digest"]
        and len(occupied) == 1
    ):
        trace.emit(
            "confirmation",
            client=OBSERVER,
            stage=stage,
            thing=INTENDED,
            digest=data["digest"],
            observed=frame["observed"],
            occupied=occupied[0],
        )


async def world(
    sealed: Path,
    host: str,
    port: int,
    trace_path: Path,
    *,
    clock: Clock = monotonic_clock,
    ready: Callable[[int], None] | None = None,
    stop: anyio.Event | None = None,
    tick_complete: Callable[[int], None] | None = None,
) -> None:
    """Serve a read-only bench, monitor the seal and record the closing clocks."""
    truth, sha = read_truth(sealed)
    if trace_path.resolve().is_relative_to(sealed.resolve()):
        raise ValueError("keep the trace outside the sealed directory")
    origin = clock()
    reason = "stopped"
    truth_file = sealed / TRUTH_FILE
    _, initial_stat = _seal_state(truth_file)
    expected = sha, initial_stat
    finished = stop if stop is not None else anyio.Event()
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("x", encoding="utf-8") as output:
        trace = Trace(output, lambda: clock() - origin, system_clock())
        trace.emit(
            "start",
            seal=sha,
            seed=truth["seed"],
            set=truth["set"],
            fidelity="SIM",
            uncertainty_ms=truth["uncertainty_ms"],
            cap_ms=truth["cap_ms"],
        )
        local = None
        try:
            local = Local(
                lambda: _open(truth, trace), {}, clock=trace.wall, monotonic=trace.elapsed
            )
            server = build_server(local, AGENT)
            server.middleware.append(_middleware(local, trace))
            app = server.streamable_http_app(streamable_http_path=PATH, host=host)

            async def supervise(gateway: Local) -> None:
                nonlocal reason
                async with mcp.Client(build_server(gateway, OBSERVER)) as observer:
                    while not finished.is_set():
                        found = _seal_state(truth_file)
                        if found != expected:
                            trace.emit("truth_changed", seal=found[0])
                            reason = "truth_changed"
                            finished.set()
                            break
                        elapsed = trace.elapsed()
                        if elapsed >= truth["cap_ms"]:
                            reason = "cap"
                            finished.set()
                            break
                        changed = await gateway.call(lambda core: cast(Bench, core).advance())
                        if changed in ("move-1", "move-2"):
                            await _confirm(observer, changed, trace)
                        if elapsed >= SCHEDULE_LIMIT_MS and not await gateway.call(
                            lambda core: cast(Bench, core).anchor_ms is not None
                        ):
                            reason = "discovery_failed"
                            finished.set()
                            break
                        if tick_complete is not None:
                            tick_complete(elapsed)
                        await anyio.sleep(0.15)

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(supervise, local)
                await listen(app, host, port, ready=ready, stop=finished)
                tasks.cancel_scope.cancel()
        except Exception:
            reason = "crash"
            raise
        finally:
            if local is not None:
                local.close()
            _close_trace(trace, truth_file, expected, reason)
