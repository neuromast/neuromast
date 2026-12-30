"""Named Linux GPIO inputs. Only the owner binds a chip, line name and offset."""

from importlib import import_module
from typing import Any

from .schema import Gpio, Obj, Program, Read


def _api() -> Any:
    try:
        api = import_module("gpiod")
        if callable(api.LineSettings) and callable(api.Chip.request_lines):
            return api
    except (ImportError, OSError, AttributeError):
        pass
    raise ValueError("install neuromast[gpio] on Linux for the gpiod v2 input API")


def available() -> bool:
    """Check the bindings without opening a GPIO chip or claiming a line."""
    try:
        _api()
    except ValueError:
        return False
    return True


def describe(path: str) -> Obj:
    """List metadata only. Never request a line during discovery."""
    with _api().Chip(path) as chip:
        info = chip.get_info()
        lines: list[Obj] = []
        for offset in range(info.num_lines):
            line = chip.get_line_info(offset)
            lines.append(
                {
                    "offset": offset,
                    "line_name": line.name,
                    "used": line.used,
                    "direction": line.direction.name.lower(),
                }
            )
        return {"chip": path, "label": info.label, "lines": lines}


def sample(device: Gpio, name: str, program: Program) -> Obj:
    api = _api()
    names = sorted(
        {
            step.channel
            for step in program.steps.values()
            if isinstance(step, Read) and step.device == name
        }
    )
    config: dict[int, Any] = {}
    with api.Chip(device.chip) as chip:
        info = chip.get_info()
        if info.label != device.label:
            raise ValueError("wrong GPIO chip")
        for channel in names:
            binding = device.channels[channel]
            if binding.offset >= info.num_lines:
                raise ValueError("GPIO offset unavailable")
            line = chip.get_line_info(binding.offset)
            if (
                line.name != binding.line_name
                or line.used
                or line.direction != api.line.Direction.INPUT
            ):
                raise ValueError("expected an unused input with the registered name")
            config[binding.offset] = api.LineSettings(
                direction=api.line.Direction.INPUT,
                bias=api.line.Bias.AS_IS,
                active_low=binding.active_low,
            )
        with chip.request_lines(config=config, consumer="neuromast") as request:
            values: list[Any] = request.get_values(list(config))
            if any(
                value not in (api.line.Value.ACTIVE, api.line.Value.INACTIVE) for value in values
            ):
                raise ValueError("invalid GPIO level")
            return {
                key: value == api.line.Value.ACTIVE
                for key, value in zip(names, values, strict=True)
            }
