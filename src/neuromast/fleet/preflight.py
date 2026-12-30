"""Check named dependencies without opening boards, running workers or pulling models."""

import importlib.util
import os
import re
from pathlib import Path

from neuromast.private_file import private_opener

from . import boards, gpio, managed, peers, process
from .models import Ollama
from .plan import Plan
from .schema import Adapter, Board, Gateway, Generate, Gpio, Host, Obj, Peer, Read
from .thermal import cpu_temperature_files

PROC_ROOT = Path("/proc")
THERMAL_ROOT = Path("/sys/class/thermal")


def _readable(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def _host_input(channel: str) -> tuple[bool, str]:
    """Check the sampler's prerequisites without reading a live counter."""
    if channel == "cpu_temperature_c":
        if any(_readable(path) for path in cpu_temperature_files(THERMAL_ROOT)):
            return True, "readable CPU thermal zone, value untested"
        return False, "check for a readable cpu-thermal or CPU-therm zone, or omit it and replan"
    if channel == "load_1m":
        if callable(getattr(os, "getloadavg", None)):
            return True, "load average API available, value untested"
        return False, "use a host with getloadavg support or omit this step and replan"
    entry = {"memory_available_mib": "meminfo", "uptime_s": "uptime"}[channel]
    if _readable(PROC_ROOT / entry):
        return True, f"readable /proc/{entry}, value untested"
    return False, f"check that procfs is mounted and /proc/{entry} is readable"


def _accessible(path: str) -> bool:
    try:
        return Path(path).is_char_device() and os.access(path, os.R_OK | os.W_OK)
    except OSError:
        return False


def _jetson() -> str:
    release = "L4T release unknown"
    try:
        line = Path("/etc/nv_tegra_release").read_text(encoding="ascii", errors="ignore")
        match = re.search(r"\bR(\d{1,3})\b.*?REVISION:\s*(\d{1,3}(?:\.\d{1,3})*)", line)
        if match:
            release = f"L4T R{match[1]}.{match[2]}"
    except OSError:
        pass
    nodes = ("/dev/nvhost-gpu", "/dev/nvhost-ctrl-gpu", "/dev/nvidia0")
    access = "GPU node accessible" if any(map(_accessible, nodes)) else "check GPU node access"
    return f"{release}, {access}, allocation unverified"


def preflight(plan: Plan) -> list[Obj]:
    checks: list[Obj] = []
    tags: dict[int, dict[str, str] | None] = {}
    seen: set[str] = set()
    models: set[tuple[str, str]] = set()
    hosts: set[str] = set()
    inputs: set[tuple[str, str]] = set()
    managers: dict[str, bool] = {}

    def check(name: str, dependency: str, ok: bool, message: str) -> None:
        checks.append({"device": name, "dependency": dependency, "ok": ok, "detail": message})

    for operation in plan.operations:
        name = operation["device"]
        device = plan.site.devices[name]
        host_name = device.host if isinstance(device, Gpio) else name
        host = plan.site.devices[host_name]
        if isinstance(host, Host) and host.kind != "linux" and host_name not in hosts:
            hosts.add(host_name)
            matched = bool(boards.host_info()[host.kind])
            label = "Jetson" if host.kind == "jetson" else "Raspberry Pi Zero 2 W"
            check(
                host_name,
                host.kind,
                matched,
                "device tree matched" if matched else "run on the registered " + label,
            )
            if matched and host.kind == "jetson":
                checks[-1]["platform"] = _jetson()
        if name not in seen:
            seen.add(name)
            if isinstance(device, Board):
                installed = importlib.util.find_spec("mpremote") is not None
                check(
                    name,
                    "mpremote",
                    installed,
                    "installed" if installed else "install neuromast[boards] in this environment",
                )
                accessible = _accessible(device.port)
                check(
                    name,
                    "serial",
                    accessible,
                    "accessible, identity unverified"
                    if accessible
                    else "check the connection, registered port and serial permissions",
                )
            elif isinstance(device, Gpio):
                installed = gpio.available()
                check(
                    name,
                    "gpiod",
                    installed,
                    "gpiod input API available"
                    if installed
                    else "install neuromast[gpio] on Linux for the gpiod v2 input API",
                )
                accessible = _accessible(device.chip)
                check(
                    name,
                    "gpio",
                    accessible,
                    "accessible, line identities unverified"
                    if accessible
                    else "check the registered chip and GPIO permissions",
                )
            elif isinstance(device, Peer):
                try:
                    peers.ssh_client(device)
                except (OSError, ValueError):
                    check(name, "ssh", False, "check OpenSSH and the private client configuration")
                else:
                    check(name, "ssh", True, "local configuration present, link untested")
            elif isinstance(device, Gateway):
                try:
                    with open(device.token_file, "rb", opener=private_opener):
                        pass
                except OSError:
                    check(name, "gateway", False, "check private token file ownership and access")
                else:
                    check(name, "gateway", True, "private token file accessible, gateway untested")
            elif isinstance(device, Adapter):
                try:
                    process.check_adapter(device)
                except (OSError, ValueError):
                    check(name, "adapter", False, "check executable, permissions and digest")
                else:
                    check(name, "adapter", True, "digest matched, adapter not started")

        step = plan.program.steps[operation["step"]]
        if isinstance(device, Host) and isinstance(step, Read):
            if (name, step.channel) not in inputs:
                inputs.add((name, step.channel))
                check(name, step.channel, *_host_input(step.channel))
            continue
        if not isinstance(step, Generate) or (name, step.model) in models:
            continue
        models.add((name, step.model))
        assert isinstance(device, Host)
        port_number = device.ollama_port
        model = device.models[step.model]
        key = "model." + step.model
        if device.managed_ollama:
            if name not in managers:
                try:
                    free = managed.check_host(device)
                except managed.ManagedError as error:
                    managers[name] = False
                    check(name, "managed_ollama", False, error.next)
                    checks[-1]["reason"] = str(error)
                except OSError:
                    managers[name] = False
                    check(name, "managed_ollama", False, "check executable and cache access")
                else:
                    managers[name] = True
                    check(name, "managed_ollama", True, "binary matched, runtime not started")
                    checks[-1]["free_mib"] = free
            if not managers[name]:
                continue
            try:
                present = managed.cached(device.managed_ollama, model)
            except managed.ManagedError as error:
                state = "digest_mismatch" if str(error) == "managed_pin_changed" else "unknown"
                check(name, key, False, error.next)
                checks[-1].update(reason=str(error), model_state=state)
                continue
            if present:
                check(name, key, True, "manifest matched, weights and GPU untested")
                checks[-1]["model_state"] = "manifest_matched"
                continue
            available: dict[str, str] | None = {}
        else:
            if port_number not in tags:
                try:
                    tags[port_number] = Ollama(port_number).tags()
                except (OSError, ValueError):
                    tags[port_number] = None
            available = tags[port_number]
        if available is None:
            check(name, key, False, "start local Ollama and check its loopback port")
            checks[-1]["model_state"] = "unknown"
        elif model.tag not in available:
            # A permitted deployment-time pull is not evidence of installed weights.
            check(
                name,
                key,
                model.allow_pull,
                "download on approved deployment"
                if model.allow_pull
                else "install the pinned model locally, downloads are disabled",
            )
            checks[-1]["model_state"] = "missing"
        elif available[model.tag] != model.sha256:
            check(name, key, False, "installed digest differs from the owner pin")
            checks[-1]["model_state"] = "digest_mismatch"
        else:
            check(name, key, True, "digest matched, inference and GPU untested")
            checks[-1]["model_state"] = "digest_matched"
    return checks


def require_installed_models(checks: list[Obj]) -> None:
    """A running revision skips preparation even on a repeat deployment."""
    for check in checks:
        if check.get("model_state") == "missing" and check["ok"]:
            check.update(
                ok=False,
                detail="restore the pinned model locally, a running revision will not download it",
            )
