"""Owner-side commissioning. Prepare a real site and a separate, scripted first rehearsal."""

import argparse
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter, ValidationError

from neuromast.gateway.times import iso, system_clock

from . import boards, cycle, gpio, process
from .commission_args import configure as configure
from .plan import Plan
from .runtime import Fleet, initialize
from .schema import (
    ESP_PINS,
    Adapter,
    BoardUID,
    Chip,
    Invoke,
    Obj,
    Port,
    Program,
    Read,
    Replay,
    Site,
)


class IdentityError(ValueError):
    """A board answered, but could not establish its identity."""


def identify(port: str) -> Obj:
    """Read only the hardware ID and supported firmware family. Withhold raw REPL text."""
    port = TypeAdapter(Port).validate_python(port)
    if ".." in port.split("/"):
        raise ValueError("use an absolute serial device under /dev")
    reply = boards.mpremote(port, boards.PROBE)
    platform = reply.get("platform")
    if platform not in ("rp2", "esp32"):
        raise IdentityError("expected a Pico or ESP32 MicroPython board")
    try:
        uid = TypeAdapter(BoardUID).validate_python(reply.get("uid"), strict=True)
    except ValidationError:
        raise IdentityError("the board returned an invalid hardware UID") from None
    identity: Obj = {"platform": platform, "uid": _uid(uid)}
    if platform == "esp32":
        variant = reply.get("variant")
        if not isinstance(variant, str) or variant not in ESP_PINS:
            raise IdentityError(
                "unrecognized MCU. Check the exact chip and matching MicroPython image"
            )
        identity["variant"] = variant
    return identity


@dataclass
class Draft:
    """Build one inventory, program and replay, with a single naming check for all sources."""

    devices: dict[str, Obj] = field(default_factory=dict[str, Obj])
    steps: dict[str, Obj] = field(default_factory=dict[str, Obj])
    readings: Obj = field(default_factory=Obj)
    observed: Obj = field(default_factory=Obj)
    supplied: Obj = field(default_factory=Obj)
    blocked: list[str] = field(default_factory=list[str])
    untested: list[str] = field(default_factory=list[str])

    def register(self, name: str, **data: object) -> None:
        if name in self.devices:
            raise ValueError(f"device name already in use: {name}")
        self.devices[name] = data

    def add(self, name: str, **step: object) -> None:
        if name in self.steps:
            raise ValueError(f"step name already in use: {name}")
        self.steps[name] = step

    def read(self, name: str, device: str, channel: str, sample: object, **options: object) -> None:
        self.add(name, op="read", device=device, channel=channel, **options)
        self.readings[name] = sample

    def plan(self, interval: int) -> Plan:
        site = Site.model_validate({"version": 1, "min_interval_s": 10, "devices": self.devices})
        program = Program.model_validate(
            {
                "version": 1,
                "name": "station",
                "interval_s": interval,
                "max_age_s": max(120, 2 * interval),
                "steps": self.steps,
            }
        )
        return Plan.build(site, program)


def _host(draft: Draft, args: argparse.Namespace, info: Obj) -> None:
    if info["os"] != "Linux":
        raise ValueError("run commission on the intended Linux host")
    profile = "pi_zero_2w" if info["pi_zero_2w"] else "jetson" if info["jetson"] else "linux"
    if args.host and args.host != profile:
        raise ValueError(f"detected {profile}, check the intended machine and device tree")
    draft.register("host", kind=profile)
    observed: Obj = {"kind": profile, "at": iso(system_clock())}
    draft.observed["host"] = observed
    for name, channel, sample in (
        ("memory", "memory_available_mib", 212),
        ("uptime", "uptime_s", 7200),
        ("cpu", "cpu_temperature_c", 41.5),
    ):
        try:
            value = cycle.host_read(channel)
            if not math.isfinite(value):
                raise ValueError("invalid counter")
            observed[channel] = value
        except (OSError, ValueError, cycle.Unavailable) as error:
            if name != "cpu":
                raise ValueError(f"check Linux /proc for {channel}") from error
            observed[channel] = None
            continue
        draft.read(name, "host", channel, sample)
    draft.add("low_memory", op="threshold", source="memory", test="below", value=64)


def _sensor(draft: Draft, mode: str, sensor: list[str]) -> None:
    board, name, *raw_pins = sensor
    pins = [int(p) for p in raw_pins]
    climate = mode in ("dht22", "shtc3")
    channels = draft.devices[board]["channels"]
    if name in channels:
        raise ValueError(f"duplicate sensor on {board}: {name}")
    channels[name] = {"mode": mode, "pin": pins[0]}
    if mode == "shtc3":
        channels[name]["scl_pin"] = pins[1]
    if climate:
        for metric, sample in (("temperature", 26), ("humidity", 51)):
            draft.read(f"{name}_{metric}", board, name, sample, metric=metric)
    elif mode == "adc":
        draft.read(name, board, name, 32768, samples=5)
    else:
        draft.read(name, board, name, True)


def _calibrate(draft: Draft, name: str, wet: str, dry: str, opened: str) -> None:
    step = draft.steps.get(name, {})
    if (
        step.get("op") != "read"
        or draft.devices[step["device"]].get("channels", {}).get(name, {}).get("mode") != "adc"
    ):
        raise ValueError(f"choose a registered ADC channel for calibration: {name}")
    first, last = int(wet), int(dry)
    if first == last or not 0 <= min(first, last) <= max(first, last) <= 65535:
        raise ValueError("use distinct wet and dry counts between 0 and 65535")
    channel = draft.devices[step["device"]]["channels"][name]
    if opened != "none":
        if not 0 <= int(opened) < min(first, last):
            raise ValueError("open_max must be below both endpoints, use none if bands overlap")
        channel["open_max"] = int(opened)
    draft.add(name + "_dry_index", op="dry_index", source=name, wet=first, dry=last)
    draft.readings[name] = last
    draft.supplied.setdefault("calibration", {})[name] = {
        "wet": first,
        "dry": last,
        "open_max": channel.get("open_max"),
    }


def _many(values: list[list[str]] | None) -> list[list[str]]:
    return values or []


def _uid(value: str) -> str:
    if set(value) in ({"0"}, {"f"}):
        raise IdentityError("replace the placeholder board ID with the observed hardware UID")
    return value


def _usb(draft: Draft, args: argparse.Namespace, candidates: list[str]) -> list[str]:
    families: dict[str, str] = {}
    pending: list[str] = []
    ports: set[Path] = set()
    for spec in _many(args.board) + _many(args.identify_dedicated):
        name, family, port, *uid = spec
        if family != "pico" and family not in ESP_PINS:
            raise ValueError("choose pico, esp32, esp32-c3 or esp32-s3")
        if not uid and port not in candidates:
            raise ValueError(f"{name}: use fleet discover to choose a connected USB board")
        path = Path(TypeAdapter(Port).validate_python(port))
        if ".." in path.parts:
            raise ValueError("choose a serial port under /dev without parent references")
        try:
            target = path.resolve()
        except RuntimeError as error:
            raise ValueError("check the serial alias for a symlink loop") from error
        if not target.is_relative_to("/dev"):
            raise ValueError("the serial alias must resolve under /dev")
        if not uid and not path.is_char_device():
            raise ValueError(f"{name}: check that the selected USB board is still connected")
        if uid and not path.is_char_device():
            draft.blocked.append(f"{name}: connect the registered board before preflight")
        if target in ports:
            raise ValueError("register each serial port only once, including aliases")
        ports.add(target)
        families[name] = family
        draft.register(name, kind="pico" if family == "pico" else "esp32", port=port, channels={})
        if family != "pico":
            draft.devices[name]["variant"] = family
        if uid:
            draft.devices[name]["uid"] = _uid(uid[0])
        else:
            pending.append(name)
    for mode in ("adc", "digital", "dht22", "shtc3"):
        for sensor in _many(getattr(args, mode)):
            if sensor[0] not in families:
                raise ValueError("each sensor needs a board registered in this command")
            _sensor(draft, mode, sensor)
    for values in _many(args.calibrate):
        _calibrate(draft, *values)
    if families:
        draft.supplied.update(boards=families, uid=[s[0] for s in _many(args.board)])
        draft.untested.append(
            "Check the exact board variant, pinout, voltages and sensor response."
        )
        for key in families:
            if not draft.devices[key]["channels"]:
                raise ValueError(f"{key}: select a sensor and its pins for this board")
    return pending


def _bind(draft: Draft, pending: list[str], interval: int) -> Plan:
    if pending:
        # Validate the entire proposal before interrupting any REPL. Temporary distinct UIDs
        # exist only on the validation copy. A live site requires each real observed UID.
        probe = Draft(devices=draft.devices.copy(), steps=draft.steps)
        for index, name in enumerate(pending):
            probe.devices[name] = draft.devices[name] | {"uid": f"{index:064x}"}
        probe.plan(interval)
        for name in pending:
            device = draft.devices[name]
            try:
                identity = identify(device["port"])
            except IdentityError as error:
                raise ValueError(f"{name}: {error}") from error
            except (OSError, ValueError) as error:
                raise ValueError(
                    f"{name}: check neuromast[boards], USB access and an idle MicroPython REPL"
                ) from error
            expected = "rp2" if device["kind"] == "pico" else "esp32"
            if identity["platform"] != expected:
                raise ValueError(f"{name}: wrong board family, check the selected USB port")
            if identity.get("variant") != device.get("variant"):
                raise ValueError(
                    f"{name}: firmware reports {identity['variant']}. Check chip, image and port "
                    f"before selecting {device['variant']}"
                )
            device["uid"] = identity["uid"]
            if "variant" in identity:
                draft.observed.setdefault("variants", {})[name] = identity["variant"]
        draft.observed["uid"] = pending
    return draft.plan(interval)


def _other_inputs(draft: Draft, args: argparse.Namespace) -> None:
    for name, path, pin, kind, unit in _many(args.sensor):
        adapter = Adapter.model_validate(
            {
                "kind": "adapter",
                "executable": path,
                "digest": "sha256:" + pin.removeprefix("sha256:"),
                "inputs": 0,
                "output": kind,
                "fact_kind": "measured",
                "unit": None if unit == "none" else unit,
            }
        )
        process.check_adapter(adapter)
        draft.register(name, **adapter.model_dump())
        draft.add(name, op="invoke", device=name, inputs=[])
        draft.readings[name] = {"number": 21.5, "boolean": True, "text": "ready"}[kind]
        draft.supplied.setdefault("sensor_inputs", []).append(name)
    if args.sensor:
        draft.untested.append("Verify each adapter, its dependencies, wiring and measured unit.")
    chips: dict[str, Obj] = {}
    for name, path, raw, line, active in _many(args.gpio):
        if active not in ("low", "high"):
            raise ValueError("choose low or high for the active GPIO level")
        chip = TypeAdapter(Chip).validate_python(path)
        offset = int(raw)
        device = Path(chip).name
        if chip not in chips:
            chips[chip] = gpio.describe(chip)
            draft.register(
                device, kind="gpio", chip=chip, host="host", label=chips[chip]["label"], channels={}
            )
        lines = chips[chip]["lines"]
        if not 0 <= offset < len(lines) or lines[offset] != {
            "offset": offset,
            "line_name": line,
            "used": False,
            "direction": "input",
        }:
            raise ValueError("check fleet gpio-info for an unused input with that name and offset")
        draft.devices[device]["channels"][name] = {
            "offset": offset,
            "line_name": line,
            "active_low": active == "low",
        }
        draft.read(name, device, name, True)
        draft.observed.setdefault("gpio_inputs", []).append(name)
    if chips:
        draft.untested.append("Verify external bias, voltage, active level and wiring.")
    routes: dict[tuple[str, str, str], str] = {}
    for name, alias, config, revision, remote in _many(args.peer):
        key = (alias, config, revision)
        if key not in routes:
            routes[key] = f"peer{len(routes)}"
            draft.register(
                routes[key],
                kind="peer",
                ssh_alias=alias,
                ssh_config=config,
                revision=revision,
                channels={},
            )
        draft.devices[routes[key]]["channels"][name] = remote
        draft.read(name, routes[key], name, 90)
    if routes:
        draft.untested.append("Test the restricted SSH snapshot and the source clock.")
        draft.supplied["peer_inputs"] = [s[0] for s in args.peer]


def _advice(draft: Draft, args: argparse.Namespace) -> None:
    flag = "low_memory"
    if args.above:
        ref, limit = args.above
        flag = "above_limit"
        draft.add(flag, op="threshold", source=ref, test="above", value=float(limit))
    if not args.model:
        if (
            args.allow_pull
            or args.require_gpu
            or args.ollama_port is not None
            or args.managed_ollama
        ):
            raise ValueError("select a pinned model with --model before setting model options")
        return
    host = draft.devices["host"]
    tag, digest = args.model
    host["models"] = {
        "local": {
            "tag": tag,
            "sha256": digest.removeprefix("sha256:"),
            "allow_pull": args.allow_pull,
            "require_gpu": args.require_gpu,
        }
    }
    if args.ollama_port is not None:
        host["ollama_port"] = args.ollama_port
    if args.managed_ollama:
        if args.ollama_port in (None, 11434):
            raise ValueError("choose a dedicated --ollama-port for the managed runtime")
        executable, sha, directory = args.managed_ollama
        host["managed_ollama"] = {
            "executable": executable,
            "digest": "sha256:" + sha.removeprefix("sha256:"),
            "models_dir": directory,
        }
    if host["kind"] == "pi_zero_2w":
        draft.untested.append("A Zero 2 W has 512 MiB. Prefer running larger models on a peer.")
    draft.supplied["model"] = tag
    draft.untested.append("Verify the pinned model, memory, runtime and any GPU allocation.")
    draft.add(
        "summary",
        op="generate",
        device="host",
        model="local",
        instruction=f"If {flag} is true, return inspect. Otherwise return wait.",
        inputs=[flag],
        choices=["inspect", "wait"],
        checks=[
            {"inputs": {flag: True}, "expected": "inspect"},
            {"inputs": {flag: False}, "expected": "wait"},
        ],
    )


def _destination(home: Path) -> None:
    """Require a new site. Check before any probe and again before publication."""
    if not home.name or ".." in home.parts:
        raise ValueError("choose a private fleet home without parent references")
    for parent in home.parents:
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError("choose an ordinary directory for the parent of the fleet home")
    if home.is_symlink() or (
        home.exists()
        and (
            not home.is_dir()
            or home.stat().st_mode & 0o777 != 0o700
            or home.stat().st_uid != os.geteuid()
            or any(home.iterdir())
        )
    ):
        raise ValueError("choose a new or empty private fleet home for --save")


def _save(home: Path, plan: Plan, files: dict[str, Obj]) -> None:
    # The plan, site and rehearsals become visible together. No existing site is updated.
    home.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".nm-stage-", dir=home.parent) as tmp:
        stage = Path(tmp)
        initialize(stage, plan.site)
        for name, data in files.items():
            fd = os.open(stage / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as stream:
                json.dump(data, stream, indent=2, allow_nan=False)
                stream.write("\n")
        with Fleet(stage) as fleet:
            if fleet.plan(plan.program)["revision"] != plan.revision:
                raise ValueError("the site changed during commissioning, review the draft")
        _destination(home)
        stage.rename(home)


def _rehearse(plan: Plan, readings: Obj) -> Obj:
    return cycle.Offline(plan, Replay(revision=plan.revision, readings=readings)).run()


def _loss(plan: Plan, readings: Obj, files: dict[str, Obj]) -> Obj | None:
    """Exercise one missing source. Prefer a lost remote link over local inputs."""
    sources = {
        ref: step.device
        for ref, step in plan.program.steps.items()
        if isinstance(step, Read | Invoke) and ref in readings and step.device != "host"
    }
    if not sources:
        return None
    device = next(
        (d for d in sources.values() if plan.site.devices[d].kind == "peer"),
        next(iter(sources.values())),
    )
    loss = {ref: None if sources.get(ref) == device else value for ref, value in readings.items()}
    files["outage.json"] = loss
    facts = _rehearse(plan, loss)
    return {
        "missing_device": device,
        "unknown": [k for k, fact in facts.items() if fact["state"] == "unknown"],
        "remaining": [k for k, fact in facts.items() if fact["state"] == "fresh"],
    }


def execute(args: argparse.Namespace) -> Obj:
    home: Path = args.home
    if args.save:
        _destination(home)
    if not 10 <= args.interval <= 1800:
        raise ValueError("choose an interval from 10 to 1800 seconds")
    found = boards.discover()
    draft = Draft()
    _host(draft, args, found["host"])
    pending = _usb(draft, args, found["candidates"])
    if args.board and not found["mpremote"]:
        draft.blocked.append("Install neuromast[boards] before deployment.")
    _other_inputs(draft, args)
    _advice(draft, args)
    plan = _bind(draft, pending, args.interval)
    facts = _rehearse(plan, draft.readings)
    files = {
        "program.json": plan.program.model_dump(exclude_defaults=True),
        "readings.json": draft.readings,
    }
    loss = _loss(plan, draft.readings, files)
    if args.save:
        _save(home, plan, files)
    return {
        "revision": plan.revision,
        "saved": args.save,
        "observed": draft.observed,
        "supplied": draft.supplied,
        "blocked": draft.blocked,
        "untested": draft.untested,
        "files": ["site.json", *files] if args.save else [],
        "inventory": plan.site.inventory(),
        "program": files["program.json"],
        "replay": {"mode": "scripted", "readings": draft.readings, "facts": facts, "outage": loss},
        "next": "preflight" if args.save else "repeat_with_save",
        "next_args": ["preflight", plan.revision] if args.save else ["--save"],
    }
