"""Bind one program to an owner inventory before touching any device."""

from dataclasses import dataclass

from neuromast.contract.canonical import digest

from .boards import compile_board
from .schema import (
    HOST_INPUTS,
    Adapter,
    Board,
    Classify,
    DryIndex,
    Fixture,
    Gateway,
    Generate,
    Gpio,
    Host,
    Invoke,
    Obj,
    Peer,
    Program,
    Read,
    Scale,
    Site,
    Step,
    fingerprint,
)


def declared_unit(site: Site, step: Step) -> str | None:
    """A unit known before sampling, shared by rehearsal, model checks and live facts."""
    if isinstance(step, Scale):
        return step.unit
    if isinstance(step, DryIndex):
        return "%"
    if isinstance(step, Invoke):
        adapter = site.devices[step.device]
        assert isinstance(adapter, Adapter)
        return adapter.unit
    if isinstance(step, Read):
        if isinstance(site.devices[step.device], Host):
            return HOST_INPUTS[step.channel]
        if step.metric:
            return "Cel" if step.metric == "temperature" else "%RH"
    return None


def is_adc_count(site: Site, step: Step) -> bool:
    if not isinstance(step, Read):
        return False
    device = site.devices[step.device]
    return isinstance(device, Board) and device.channels[step.channel].mode == "adc"


@dataclass(frozen=True)
class Plan:
    site: Site
    program: Program
    order: list[str]
    scripts: dict[str, str]
    operations: list[Obj]
    revision: str
    local_only: bool

    @classmethod
    def build(cls, site: Site, program: Program) -> "Plan":
        order = program.order(site)
        scripts: dict[str, str] = {}
        operations: list[Obj] = []
        # On a real site even replacing the active graph with a fixture requires review.
        local_only = all(
            isinstance(d, Fixture) or (isinstance(d, Host) and d.kind == "linux" and not d.models)
            for d in site.devices.values()
        )
        for name in order:
            step = program.steps[name]
            if not isinstance(step, Read | Generate | Classify | Invoke):
                continue
            device = site.devices[step.device]
            item: Obj = {"device": step.device, "kind": device.kind, "step": name}
            if isinstance(device, Board):
                if step.device in scripts:
                    continue
                source = compile_board(device, step.device, program)
                scripts[step.device] = source
                item.update(
                    operation=(
                        "install_boot_sampler_and_reset"
                        if device.deployment == "resident"
                        else "interrupt_repl_and_run_in_ram"
                    ),
                    digest=digest(source.encode()),
                )
            elif isinstance(device, Host) and isinstance(step, Read):
                item.update(operation="read_host", channel=step.channel)
            elif isinstance(device, Host) and isinstance(step, Generate):
                model = device.models[step.model]
                item.update(operation="verify_and_generate", model=model.model_dump())
                # Bind changed check prompts to a new approval. Leave unaffected plans intact.
                if step.checks:
                    units = {
                        ref: unit
                        for ref in step.inputs
                        if (unit := declared_unit(site, program.steps[ref])) is not None
                    }
                    counts = [ref for ref in step.inputs if is_adc_count(site, program.steps[ref])]
                    if units:
                        item["check_units"] = units
                    if counts:
                        item["check_adc_counts"] = counts
                if device.managed_ollama:
                    item.update(
                        runtime="start_verified_local_runtime_then_stop_after_cycle",
                        runtime_digest=device.managed_ollama.digest,
                    )
            elif isinstance(device, Host) and isinstance(step, Classify):
                item.update(operation="linear_classifier", digest=fingerprint(step.model_dump()))
                if device.kind == "linux":
                    operations.append(item)
                    continue
            elif isinstance(device, Adapter):
                item.update(operation="invoke_installed_adapter", digest=device.digest)
            elif isinstance(device, Gateway):
                item.update(operation="observe_local_gateway")
            elif isinstance(device, Gpio) and isinstance(step, Read):
                item.update(operation="read_gpio_input", host=device.host, channel=step.channel)
            elif isinstance(device, Peer) and isinstance(step, Read):
                item.update(
                    operation="read_peer_snapshot",
                    revision=device.revision,
                    channel=step.channel,
                )
            elif isinstance(device, Fixture):
                item.update(operation="read_simulation")
                operations.append(item)
                continue
            local_only = False
            operations.append(item)
        revision = fingerprint(
            {
                "engine": 1,
                "site": site.model_dump(),
                "program": program.model_dump(),
                "operations": operations,
            }
        )
        return cls(site, program, order, scripts, operations, revision, local_only)

    def describe(self) -> Obj:
        description: Obj = {
            "revision": self.revision,
            "program": self.program.model_dump(),
            "order": self.order,
            "operations": self.operations,
            "requires_owner": not self.local_only,
        }
        # A gateway or peer supplies its unit with the live reading. A scripted scalar
        # cannot verify that part of the prompt, so flag it for the reviewer.
        live_only = {
            ref
            for step in self.program.steps.values()
            if isinstance(step, Generate) and step.checks
            for ref in step.inputs
            if isinstance(source := self.program.steps[ref], Read)
            and isinstance(self.site.devices[source.device], Peer | Gateway)
        }
        if live_only:
            description["live_only_units"] = sorted(live_only)
        return description
