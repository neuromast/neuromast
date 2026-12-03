"""Deterministic native equipment, console actions and clocks for the nm05 fixtures."""

import argparse
import json
import secrets
from pathlib import Path

from .config import FIXTURES, Config, Installation, Obj, checked, decode
from .instrument import Acknowledgement, Instrument, Journal, NativeRecord, Status
from .stdio import Node, Refusal, serve

PRINTER = "nm-sim-p1s"
SPECTRO = "nm-sim-spectro"
TRAY = "nm-sim-tray"
SPECTRUM = b"nm,counts\n400,1021\n500,1877\n600,1543\n700,902\n"
FRAME = b"\xff\xd8\xff\xe0nm-sim-tray masked frame fixture\xff\xd9"


def installation(name: str, config: Path | None = None) -> Installation:
    driver = checked("driver", decode((FIXTURES / f"{name}.driver.json").read_bytes()))
    installed = decode((FIXTURES / f"{name}.installed.json").read_bytes())
    actions: Obj = installed.get("actions", {})
    if config:
        types = {k: v["type"] for k, v in driver["config"].items()}
        launch = Config.load(config, types, output=bool(actions))
    else:
        ops = {ref: list(action["nm:site"]["qual"]) for ref, action in actions.items()}
        launch = Config(installed["id"], "authority" if actions else "driver_host", {}, ops, {})
    records = [decode(f.read_bytes()) for f in (FIXTURES / "records").glob("qual-*.json")]
    return Installation(
        launch,
        installed,
        (FIXTURES / f"{name}.manifest.json").read_bytes(),
        {r["id"]: r for r in records},
        simulated=True,
    )


class SimController:
    complete_history = False

    def __init__(self, name: str):
        self.printer = name == PRINTER
        self.interface = f"{name} simulated interface 0.1"
        self.now = 5000 if self.printer else 1000
        self.state = "running" if self.printer else "idle"
        self.job = "J-5521" if self.printer else "R-0930"
        self.serial = 930
        self.history: dict[str, Obj] = {}

    def status(self) -> Status:
        if self.printer:
            pack = [
                {"n": "job_state", "vs": self.state.upper()},
                {"n": "job", "vs": self.job},
                {"n": "nozzle_temp", "u": "Cel", "v": 220},
            ]
        else:
            pack = [
                {"n": "run_state", "vs": "IDLE" if self.state == "idle" else "ACQUIRING"},
                {"n": "last_run", "vs": self.job},
            ]
        return Status(self.state, self.job, pack)

    def submit(
        self, ref: str, op: str, args: Obj, job: str | None, client_ref: str | None, end: int
    ) -> Acknowledgement:
        applies = self.now + (3120 if self.now == 510000 else 0)
        if applies >= end:
            raise Refusal(
                "expired",
                "adm.end",
                value=applies,
                unit="ms",
                bound=end,
                enforcer="instrument",
                native={"code": "E_NOT_AFTER", "text": "request past not_after"},
                retry="new_admission",
            )
        if op == "start":
            self.serial += 1
            self.job = f"R-{self.serial:04d}"
            self.state = "running"
            if self.serial == 931:
                raise TimeoutError
            return Acknowledgement({"run": self.job}, self.job, running=True)
        self.state = {"pause": "paused", "resume": "running", "cancel": "idle"}[op]
        if op == "resume" and client_ref is not None:
            self.history[client_ref] = {"job": job, "state": "RUNNING", "seq": client_ref}
            raise TimeoutError
        return Acknowledgement(
            {"seq": client_ref, "ack": "success"} if self.printer else {"run": job}
        )

    def lookup(self, client_ref: str) -> NativeRecord | None:
        self.now += 2000
        found = self.history.get(client_ref)
        return NativeRecord("completed", found, self.job) if found and self.now >= 64000 else None

    def stop(self, scope: str, cmd: str) -> Obj:
        self.state = "idle"
        return {"state": "safe", "basis": "native"}


class SimInstrument(Instrument):
    def __init__(self, install: Installation, journal: Journal):
        native = SimController(install.model.split("@")[0])
        self.native = native
        if native.printer:
            schedule = [
                (9000, "a91e04c7d2b83f65"),
                (60000, "3b77e0915acd2f48"),
                (90000, "e41d9c06b85a7f23"),
            ]
        else:
            schedule = [
                (2000, "66f0a2b4c8d1e357"),
                (401000, "0d5e7a91c3b2f486"),
                (500000, "5a0c7e2b91d4f683"),
                (505000, "c2e85f1a07b3d946"),
                (510000, "71a4c8e20f93b5d6"),
                (520000, "82b5d9f310a4c6e7"),
                (1500, "93c6eaf421b5d7f8"),
            ]
        # Persist the simulated instrument separately from the adapter's command and run tables.
        journal.db.execute(
            "CREATE TABLE IF NOT EXISTS simulator (id INTEGER PRIMARY KEY, data TEXT)"
        )
        saved = journal.db.execute("SELECT data FROM simulator WHERE id=1").fetchone()
        boot = "a3" if native.printer else "s1"
        rev = 4 if native.printer else 2
        self.steps = 0
        self.clock_offset = 0
        if saved:
            previous: Obj = json.loads(saved[0])
            native.state, native.job = previous["state"], previous["job"]
            native.serial, native.history = previous["serial"], previous["history"]
            self.steps = previous["steps"]
            self.clock_offset = previous["elapsed"]
            boot, rev = ("a" if native.printer else "s") + str(previous["boot"] + 1), 0
        self.schedule = iter(schedule[self.steps :])
        self.next_nonce = ""
        super().__init__(
            install,
            native,
            journal,
            clock=lambda: native.now,
            nonce=lambda: self.next_nonce,
            wall_ms=lambda: self.clock_offset + native.now,
            boot=boot,
            rev=rev,
        )

    def dispatch(self, method: str, p: Obj) -> Obj | None:
        native = self.native
        if method == "challenge":
            self.steps += 1
            native.now, self.next_nonce = next(
                self.schedule, (native.now + 1, secrets.token_hex(8))
            )
        if method == "hello" and self.connected and native.now == 520000 and not native.printer:
            self.clock_offset += native.now
            self.boot, self.rev, native.now = "s2", 0, 1000
        if method == "read" and "refs" in p:
            if native.printer and native.now == 5000:
                native.now = 8000
            elif not native.printer and native.serial == 931:
                # A panel run and the scripted owner's release are outside the RPC session.
                native.serial, native.job, native.state, native.now = 932, "R-0932", "idle", 400000
                self.seq = 8
                self.release_fence("acquire")
        try:
            result = super().dispatch(method, p)
        except Refusal as exc:
            if native.printer and exc.data["field"] == "job" and native.state == "idle":
                raise Refusal(
                    "prereq",
                    "job",
                    enforcer="instrument",
                    native={"code": "E_NO_JOB", "text": "no active job"},
                ) from exc
            raise
        if method == "write" and result and not (p.get("dry") or result.get("dup")):
            self.later_status(p)
        state = {
            "state": native.state,
            "job": native.job,
            "serial": native.serial,
            "history": native.history,
            "elapsed": self.wall_ms(),
            "steps": self.steps,
            "boot": int(self.boot[1:]),
        }
        with self.journal.db:
            self.journal.db.execute(
                "INSERT OR REPLACE INTO simulator VALUES (1,?)", (json.dumps(state),)
            )
        return result

    def later_status(self, p: Obj) -> None:
        native = self.native
        cmd, args, job = p["cmd"], p["args"], native.job
        op = args["op"]
        if native.printer:
            if op == "pause":
                native.now += 1400
                self.event(
                    cmd,
                    "completed",
                    native.now,
                    {"job": job, "state": "PAUSED"},
                    rb=native.status().pack[-1:],
                )
            elif op == "cancel":
                native.now += 1800
                self.event(
                    cmd,
                    "completed",
                    native.now,
                    {"job": job, "state": "CANCELLED"},
                    result={"ref": f"native:{job}/record"},
                )
        elif op == "start" and native.serial == 933:
            native.now += 15000
            self.event(cmd, "running", native.now, {"run": job}, progress=0.5)
            native.now += 15000
            native.state = "idle"
            blob = self.result_handle(SPECTRUM, "text/csv", 600000, "ev:r0933-spectrum")
            self.event(
                cmd,
                "completed",
                native.now,
                {"run": job},
                result={"ref": f"native:{job}/spectrum", **blob, "sample": args["program"]},
            )
        elif op == "cancel":
            native.now += 800 if self.boot == "s2" else 900
            self.event(cmd, "completed", native.now, {"run": job, "state": "IDLE"})
            if "of" in args:
                self.event(args["of"], "cancelled", native.now, {"run": job, "state": "CANCELLED"})


class SimTray(Node):
    def __init__(self, install: Installation):
        self.now = 15000
        super().__init__(install, boot="t1", rev=1, cmds=8, clock=lambda: self.now)
        self.seq = 3

    def health(self) -> Obj:
        self.now = 16000
        return {**super().health(), "compute": self.install.installed["nm:compute"]}

    def samples(self, refs: list[str]) -> Obj:
        covered = self.now >= 80000
        out: Obj = {"pack": []}
        for ref in refs:
            if ref == "lens":
                out["pack"].append({"n": ref, "vs": "covered" if covered else "clear"})
            elif ref == "tray_frame":
                blob = self.handles.put(FRAME, "image/jpeg", 600000, "ev:t1-000004")
                expires = blob.pop("expires")
                out["captures"] = [{"n": ref, **blob, "frame": 19950, "expires": expires}]
            elif ref == "tray" and not covered:
                items = [
                    {"region": "p1", "cls": "occupied", "count": 1, "score": 0.97, "cov": 1.0},
                    {"region": "p2", "cls": "empty", "score": 0.93, "cov": 1.0},
                    {"region": "p3", "cov": 0.35, "why": "occluded"}
                    if self.now < 50000
                    else {"region": "p3", "cls": "empty", "score": 0.9, "cov": 1.0},
                    {"region": "p4", "cls": "occupied", "count": 1, "score": 0.88, "cov": 0.92},
                ]
                model = self.install.installed["properties"]["tray"]["nm:detect"]["model"]
                out["claims"] = [{"n": ref, "frame": self.now - 50, "model": model, "items": items}]
            else:
                out.setdefault("unknown", []).append(
                    {"n": ref, "why": "blind" if covered else "no_response"}
                )
        return out

    def read(self, params: Obj) -> Obj:
        if "refs" in params:
            self.now = {3: 20000, 4: 20100, 6: 80000}.get(self.seq, self.now)
        if "handle" in params and self.seq >= 7:
            self.now = 620101
        result = super().read(params)
        if "handle" in params and self.seq == 5:
            self.now = 50000
            report = super().read({"refs": ["lens", "tray"]})
            self.notifications.append({"jsonrpc": "2.0", "method": "report", "params": report})
        return result


def main(name: str) -> None:
    parser = argparse.ArgumentParser(prog=name)
    parser.add_argument("--config", type=Path, required=True)
    config: Path = parser.parse_args().config
    install = installation(name, config)
    if name == TRAY:
        serve(SimTray(install))
    else:
        journal = Journal.for_installation(config, install.config.thing)
        try:
            serve(SimInstrument(install, journal))
        finally:
            journal.db.close()
