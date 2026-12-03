"""Read fresh P1S LAN reports and submit only commissioned native commands."""

import argparse
import ipaddress
import math
import re
import secrets
import ssl
import threading
import time
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, TypeGuard, cast

from .config import Config, Installation, Obj, decode, digest, encode, read_only
from .instrument import (
    Acknowledgement,
    Instrument,
    Journal,
    NativeRecord,
    NotSent,
    Status,
    pulse_bound,
)
from .stdio import MASK, Refusal, Requests, serve

INTERFACE = "Bambu P1S LAN MQTT 3.1.1"
STOP_OPS = {"print": "cancel", "chamber_light": "off"}
# Capability, push_status member, SenML unit (where applicable).
FIELDS = {
    "job_state": ("gcode_state", ""),
    "job": ("subtask_id", ""),
    "nozzle_temp": ("nozzle_temper", "Cel"),
    "bed_temp": ("bed_temper", "Cel"),
    "progress": ("mc_percent", "%"),
    "stage": ("stg_cur", ""),
    "errors": ("print_error", ""),
    "hms": ("hms", ""),
}


def _object(value: object) -> TypeGuard[Obj]:
    return isinstance(value, dict)


class FinalGate(Protocol):
    def arm(self, ref: str, op: str, job: str | None, end: int) -> bool:
        """Arm the independent final enabling path for this operation and deadline."""
        ...


class MqttClient(Protocol):
    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj: ...


class PahoMqtt:
    def __init__(
        self,
        address: str,
        serial: str,
        access_code: bytes,
        ca_file: str,
        give_way: threading.Event | None = None,
    ):
        ip = ipaddress.ip_address(address)
        if not ip.is_private or ip.is_unspecified or ip.is_multicast:
            raise ValueError("expected a printer LAN address")
        if not re.fullmatch(r"[A-Za-z0-9]+", serial):
            raise ValueError("invalid printer serial")
        self.address = address
        self.topic = f"device/{serial}"
        self._code = access_code
        self.tls = ssl.create_default_context(cafile=ca_file or None)
        # Set while a stop waits: the exchange in progress ends instead of holding it back.
        self.give_way = give_way or threading.Event()

    def exchange(
        self, payload: Obj, accepts: Callable[[Obj], bool], before_publish: Callable[[], None]
    ) -> Obj:
        """Use one clean session and wait for SUBACK before publishing at QoS zero.

        A failure before the request was handed to the link raises `NotSent`, and so does
        giving way to a pending stop before then.
        """
        if self.give_way.is_set():
            raise NotSent("a stop is pending")
        try:
            mqtt = import_module("paho.mqtt.client")
        except ModuleNotFoundError as exc:
            raise NotSent("paho-mqtt is unavailable") from exc
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            clean_session=True,
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=False,
        )
        subscribed = False
        answer: Obj | None = None
        handed = False  # From the publish call on, the request may have left.
        sent = False
        report = self.topic + "/report"

        def on_connect(_: Any, _data: Any, _flags: Any, code: Any, _props: Any) -> None:
            if code.is_failure or client.subscribe(report)[0] != 0:
                raise OSError("printer subscription refused")

        def on_subscribe(_: Any, _data: Any, _mid: int, codes: list[Any], _props: Any) -> None:
            nonlocal subscribed
            if not codes or any(code.is_failure for code in codes):
                raise OSError("printer subscription refused")
            subscribed = True

        def on_message(_: Any, _data: Any, message: Any) -> None:
            nonlocal answer
            if not sent or message.topic != report or message.retain:
                return
            try:
                obj = decode(message.payload)
            except (ValueError, RecursionError):
                return
            if accepts(obj):
                answer = obj

        client.username_pw_set("bblp", self._code)
        client.tls_set_context(self.tls)
        client.on_connect, client.on_subscribe, client.on_message = (
            on_connect,
            on_subscribe,
            on_message,
        )
        client.connect_timeout = 3
        try:
            client.connect(self.address, 8883, keepalive=15)
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if client.loop(timeout=0.1) != 0:
                        raise OSError("printer disconnected")
                    if self.give_way.is_set():
                        raise OSError("a stop is pending")
                    if subscribed and not sent:
                        before_publish()
                        handed = True
                        if (
                            client.publish(
                                self.topic + "/request", encode(payload), qos=0, retain=False
                            ).rc
                            != 0
                        ):
                            raise OSError("publish failed")
                        sent = True
                    if answer is not None:
                        return answer
                raise TimeoutError("printer reply timed out")
            finally:
                client.disconnect()
        except OSError as exc:
            if handed or isinstance(exc, NotSent):
                raise
            raise NotSent(str(exc)) from exc


def read_status_report(client: MqttClient) -> Obj:
    seq = str(secrets.randbelow(2**31))

    def is_status(obj: Obj) -> bool:
        report = obj.get("print")
        return _object(report) and report.get("command") == "push_status"

    return cast(
        Obj,
        client.exchange(
            {"pushing": {"sequence_id": seq, "command": "pushall"}}, is_status, lambda: None
        )["print"],
    )


def status_readings(report: Obj) -> list[Obj]:
    """Project the allow-listed native report fields without normalising the job state."""
    pack: list[Obj] = []
    for ref, (key, unit) in FIELDS.items():
        value = report.get(key)
        if value is None:
            continue
        if unit:
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if type(value) is not bool and math.isfinite(number):
                pack.append({"n": ref, "u": unit, "v": number})
        else:
            pack.append(
                {"n": ref, "vs": value if isinstance(value, str) else encode(value).decode()}
            )
    return pack


class P1S:
    interface = INTERFACE
    complete_history = False

    def __init__(
        self,
        client: MqttClient,
        install: Installation,
        clock: Callable[[], int],
        gate: FinalGate | None = None,
    ):
        self.client = client
        self.install = install
        self.clock = clock
        self.gate = gate

    def status(self) -> Status:
        msg = read_status_report(self.client)
        pack = status_readings(msg)
        raw_state = msg.get("gcode_state")
        state = {
            "IDLE": "idle",
            "FINISH": "idle",
            "FAILED": "idle",
            "RUNNING": "running",
            "PAUSE": "paused",
        }.get(raw_state if isinstance(raw_state, str) else "", "unknown")
        lights = msg.get("lights_report", [])
        if isinstance(lights, list):
            for light in cast(list[object], lights):
                if _object(light) and light.get("node") == "chamber_light":
                    if mode := light.get("mode"):
                        pack.append({"n": "light_state", "vs": str(mode)})
                    break
        job = msg.get("subtask_id")
        return Status(state, str(job) if job is not None else None, pack)

    def _qualification(self, ref: str, op: str) -> Obj:
        qual = self.install.qualification(ref, op, self.interface)
        if not qual or self.install.simulated:
            raise Refusal("unavailable", "op", value=op, retry="after_owner")
        return qual

    def check(self, ref: str, op: str) -> Obj:
        if (ref, op) not in {("print", "pause"), ("print", "cancel"), ("chamber_light", "pulse")}:
            raise Refusal("unavailable", "op", value=op, retry="after_owner")
        qual = self._qualification(ref, op)
        if ref == "chamber_light":
            self.check_stop(ref)
        # Stock MQTT cannot convey a controller-enforced not-after or operate a final gate.
        if qual["admit"] == "gate" and self.gate is not None:
            return qual
        if qual["admit"] != "submit" or op == "pause":
            raise Refusal("unavailable", "admit", retry="after_owner")
        return qual

    def check_stop(self, ref: str) -> None:
        op = STOP_OPS.get(ref)
        if op is None:
            raise Refusal("unavailable", "scope", retry="after_owner")
        self._qualification(ref, op)

    def _command(
        self,
        group: str,
        command: str,
        fields: Obj,
        before: Callable[[], None],
        client_ref: str | None = None,
    ) -> Acknowledgement:
        seq = client_ref or str(secrets.randbelow(2**31))

        def matches(obj: Obj) -> bool:
            reply = obj.get(group)
            return (
                _object(reply)
                and reply.get("sequence_id") == seq
                and reply.get("command") == command
                and "result" in reply
            )

        reply = self.client.exchange(
            {group: {"sequence_id": seq, "command": command, **fields}}, matches, before
        )[group]
        if str(reply["result"]).lower() != "success":
            raise Refusal(
                "prereq",
                "op",
                enforcer="instrument",
                native={
                    "code": str(reply.get("reason", reply["result"])),
                    "text": str(reply.get("reason", reply["result"])),
                },
            )
        return Acknowledgement(reply)

    def submit(
        self, ref: str, op: str, args: Obj, job: str | None, client_ref: str | None, end: int
    ) -> Acknowledgement:
        qual = self.check(ref, op)
        action = self.install.actions[ref]
        reserve = action["nm:limits"]["apply_ms"] + args.get("for_ms", 0)

        def in_window() -> None:
            left = (end - self.clock()) & MASK
            if left <= reserve + action["nm:limits"]["settle_ms"] or left >= 2**31:
                raise Refusal("expired", "adm.end", retry="new_admission")
            if qual["admit"] == "gate" and (
                self.gate is None or not self.gate.arm(ref, op, job, end)
            ):
                raise Refusal("interlock", "gate")

        if ref == "chamber_light":
            duration = args.get("for_ms")
            if type(duration) is not int or not 1 <= duration <= pulse_bound(action["nm:limits"]):
                raise Refusal("prereq", "for_ms")
            return self._command(
                "system",
                "ledctrl",
                {
                    "led_node": "chamber_light",
                    "led_mode": "flashing",
                    "led_on_time": duration,
                    "led_off_time": 1,
                    "loop_times": 1,
                    "interval_time": 0,
                },
                in_window,
                client_ref,
            )
        return self._command(
            "print", {"pause": "pause", "cancel": "stop"}[op], {}, in_window, client_ref
        )

    def lookup(self, client_ref: str) -> NativeRecord | None:
        return None  # push_status contains no documented complete client-reference history.

    def stop(self, scope: str, cmd: str) -> Obj:
        refs = [
            ref
            for ref, action in self.install.actions.items()
            if scope == "all" or scope == action["nm:stop"]
        ]
        if not refs:
            raise Refusal("unsupported", "scope")
        native: Obj = {}
        reached = True
        for ref in refs:
            try:
                self.check_stop(ref)
                if ref == "chamber_light":
                    ack = self._command(
                        "system",
                        "ledctrl",
                        {"led_node": ref, "led_mode": "off"},
                        lambda: None,
                    )
                else:
                    ack = self._command("print", "stop", {}, lambda: None)
                native[ref] = ack.native
            except Refusal as exc:
                reached = False
                native[ref] = exc.data
            except OSError:
                reached = False
                native[ref] = {"reason": "no_response"}
        return {
            "state": "stopping" if reached else "not_reached",
            "basis": "native" if reached else "reported",
            "native": native[refs[0]] if len(refs) == 1 else native,
        }


class PrinterAdapter(Instrument):
    def __init__(
        self,
        install: Installation,
        client: MqttClient,
        journal: Journal,
        gate: FinalGate | None = None,
        clock: Callable[[], int] | None = None,
    ):
        start = time.monotonic_ns()

        def monotonic() -> int:
            return (time.monotonic_ns() - start) // 1_000_000

        clock = clock or monotonic
        self.printer = P1S(client, install, clock, gate)
        super().__init__(install, self.printer, journal, clock=clock)

    def dispatch(self, method: str, p: Obj) -> Obj | None:
        if method == "challenge" and p["ref"] == "chamber_light":
            self._output(p["ref"])
            self.printer.check(p["ref"], "pulse")
        return super().dispatch(method, p)

    def read(self, params: Obj) -> Obj:
        result = super().read(params)
        if "cmd" not in params or result["state"] not in ("accepted", "running"):
            return result
        cmd = params["cmd"]
        row = self.journal.command(cmd)
        if not row:
            return result
        try:
            status = self.printer.status()
        except OSError:
            return result
        if row["ref"] == "chamber_light":
            for reading in status.pack:
                if reading["n"] != "light_state":
                    continue
                mode = reading["vs"]
                if result["state"] == "accepted" and mode == "flashing":
                    self.event(cmd, "running", self.clock(), {"mode": mode}, rb=[reading])
                elif result["state"] == "running" and mode == "off":
                    self.event(cmd, "completed", self.clock(), {"mode": mode}, rb=[reading])
                elif mode == "off" and self.clock() >= self.pulse_ends[cmd]:
                    # A flash that ended unseen: its whole window has passed and it reads off.
                    self.event(
                        cmd,
                        "completed",
                        self.clock(),
                        {"mode": mode},
                        rb=[reading],
                        basis="reported",
                    )
            return super().read(params)
        args = decode(row["args"])
        job = args.get("job") or self.journal.job(args["of"], row["ref"])
        expected = {"pause": "paused", "cancel": "idle"}.get(row["op"])
        if status.job == job and status.state == expected:
            evidence = {
                "job": job,
                "state": next(v["vs"] for v in status.pack if v["n"] == "job_state"),
            }
            self.event(cmd, "completed", self.clock(), evidence, rb=status.pack)
            return super().read(params)
        return result

    def check_operation(self, ref: str, op: str, record: Obj) -> None:
        self.printer.check(ref, op)


def load_printer(path: Path) -> Installation:
    installed = path.with_name("installed.json")
    types = {"address": "string", "serial": "string", "access_code": "secret", "ca_file": "string"}
    description = decode(installed.read_bytes()) if installed.exists() else {}
    cfg = Config.load(path, types, output=bool(description.get("actions")))
    if description:
        if description.get("actions") and description["nm:site"].get("locator") != (
            "vendor-serial:" + cfg.values["serial"]
        ):
            raise ValueError("installed printer serial differs from launcher config")
        records = [decode(p.read_bytes()) for p in path.parent.glob("qual-*.json")]
        return Installation(
            cfg,
            description,
            path.with_name("manifest.json").read_bytes(),
            {r["id"]: r for r in records},
        )
    props = {
        ref: {
            "type": "number" if unit else "string",
            "readOnly": True,
            "nm:type": "measure" if unit else "state",
            "nm:kind": "measured",
            "nm:fresh": {"period_s": 5, "max_age_s": 15},
            **({"unit": unit} if unit else {}),
        }
        for ref, (_, unit) in FIELDS.items()
    }
    return read_only(
        cfg,
        {
            "title": "Bambu P1S LAN status",
            "version": {"model": "p1s-lan@0.1.0"},
            "properties": props,
        },
        digest(Path(__file__).read_bytes()),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    path: Path = parser.parse_args().config
    install = load_printer(path)
    cfg = install.config
    requests = Requests()
    client = PahoMqtt(
        cfg.values["address"],
        cfg.values["serial"],
        cfg.secrets.pop("access_code"),
        cfg.values["ca_file"],
        requests.stop_pending,
    )
    journal = Journal.for_installation(path, cfg.thing) if install.actions else Journal(":memory:")
    try:
        serve(PrinterAdapter(install, client, journal), requests)
    finally:
        journal.db.close()


if __name__ == "__main__":
    main()
