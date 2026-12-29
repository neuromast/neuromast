"""Explain preflight results without probing a device or claiming a physical observation."""

from .plan import Plan
from .schema import (
    Adapter,
    Board,
    Classify,
    Fixture,
    Gateway,
    Generate,
    Gpio,
    Host,
    Invoke,
    Obj,
    Peer,
    Read,
    sources,
)


def _device(plan: Plan, name: str, steps: list[str]) -> Obj:
    """Only expose public names and fixed check codes. Bindings stay in the owner review."""
    device = plan.site.devices[name]
    required: list[str] = []
    info: Obj = {"kind": device.kind, "steps": steps, "owner_checks": required}
    uses = [plan.program.steps[ref] for ref in steps]
    if isinstance(device, Fixture):
        info["family"] = device.family
    elif isinstance(device, Board):
        info.update(profile=device.profile, deployment=device.deployment)
        required.extend(
            [
                "confirm_dedicated_board_and_backup",
                "verify_firmware_and_board_identity",
                "check_pins_voltage_and_bias",
                "verify_boot_file_and_reset_recovery"
                if device.deployment == "resident"
                else "confirm_repl_interruption_is_safe",
            ]
        )
        modes = {device.channels[step.channel].mode for step in uses if isinstance(step, Read)}
        if "adc" in modes:
            required.append("calibrate_adc_and_test_disconnect")
        if "digital" in modes:
            required.append("verify_idle_change_and_return")
        if modes.intersection({"dht22", "shtc3"}):
            required.append("compare_with_reference_sensor")
    elif isinstance(device, Gpio):
        info["host"] = device.host
        required.extend(["verify_input_line_and_bias", "verify_idle_change_and_return"])
    elif isinstance(device, Peer):
        required.extend(["verify_restricted_snapshot_and_clocks", "check_origin_loss_and_recovery"])
    elif isinstance(device, Gateway):
        required.append("verify_gateway_access_and_fact_origin")
    elif isinstance(device, Adapter):
        required.append("verify_read_only_worker_and_reference_output")
    else:
        if device.kind != "linux":
            required.append("confirm_physical_host")
        if any(isinstance(step, Read) and step.device == name for step in uses):
            required.append("compare_host_counters")
        models = [step for step in uses if isinstance(step, Generate)]
        if models:
            required.extend(["verify_model_answers", "measure_memory_and_latency"])
            if any(device.models[step.model].require_gpu for step in models):
                required.append("verify_required_gpu_allocation")
            elif device.kind == "jetson":
                required.append("verify_gpu_allocation_if_claimed")
    return info


def readiness(plan: Plan, checks: list[Obj]) -> Obj:
    """Trace failed prerequisites and fixture inputs independently in dependency order.

    A failed model check does not discredit an unrelated counter on the same host.
    Peer and gateway inputs can themselves be simulated. Only a sample can say.
    """
    failed: set[tuple[str, str]] = {
        (item["device"], item["dependency"]) for item in checks if not item["ok"]
    }
    unavailable = {name for name, _ in failed}
    uses: dict[str, list[str]] = {}
    fixtures: set[str] = set()
    blocked: set[str] = set()
    for ref in plan.order:
        step = plan.program.steps[ref]
        inputs = sources(step)
        if fixtures.intersection(inputs):
            fixtures.add(ref)
        if ("host", "clock") in failed or blocked.intersection(inputs):
            blocked.add(ref)
        if not isinstance(step, Read | Generate | Classify | Invoke):
            continue
        name = step.device
        device = plan.site.devices[name]
        uses.setdefault(name, []).append(ref)
        if isinstance(device, Fixture):
            fixtures.add(ref)
        elif isinstance(device, Host):
            if (name, device.kind) in failed:
                blocked.add(ref)
            if isinstance(step, Read) and (name, step.channel) in failed:
                blocked.add(ref)
            if isinstance(step, Generate) and (
                (name, "managed_ollama") in failed or (name, "model." + step.model) in failed
            ):
                blocked.add(ref)
        else:
            if name in unavailable:
                blocked.add(ref)
            if isinstance(device, Gpio):
                # GPIO implicitly uses a host even in a plan with no host counters.
                host = plan.site.devices[device.host]
                uses.setdefault(device.host, []).append(ref)
                if (device.host, host.kind) in failed:
                    blocked.add(ref)
    return {
        "physical_verification": "requires_separate_witness",
        "fixture_dependent_steps": [ref for ref in plan.order if ref in fixtures],
        "blocked_steps": [ref for ref in plan.order if ref in blocked],
        "devices": {name: _device(plan, name, steps) for name, steps in uses.items()},
    }
