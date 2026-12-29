"""Owner inventory and the dataflow language available to an agent.

No executable, connection string, pin number or download URL comes from a program.
"""

import json
from typing import Annotated, Any, Literal, Self, TypeAlias, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from neuromast.contract.canonical import canonical_json, digest

Obj: TypeAlias = dict[str, Any]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Revision = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Port = Annotated[str, Field(pattern=r"^/dev/[a-zA-Z0-9_./:+-]{1,180}$")]
BoardUID = Annotated[str, Field(pattern=r"^([0-9a-f]{2}){4,32}$")]
Chip = Annotated[str, Field(pattern=r"^/dev/gpiochip[0-9]{1,3}$")]
Number = Annotated[float, Field(ge=-1e12, le=1e12)]
Text = Annotated[str, Field(min_length=1, max_length=512)]
Scalar: TypeAlias = bool | Number | Text
Unit = Annotated[str, Field(min_length=1, max_length=16, pattern=r"^[a-zA-Z0-9%./_-]+$")]
Refs = Annotated[list[Name], Field(max_length=16)]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)

    @field_validator("version", "samples", mode="before", check_fields=False)
    @classmethod
    def integer_literal(cls, value: object) -> int:
        # Literal[1] alone also accepts True, which changes the meaning of device settings.
        if type(value) is not int:
            raise ValueError("expected an integer")
        return value


class Replay(Spec):
    revision: Revision
    readings: dict[Name, Scalar | None] = Field(max_length=32)


class Channel(Spec):
    mode: Literal["adc", "digital", "dht22", "shtc3"]
    pin: int = Field(ge=0, le=48)
    # On SHTC3 channels pin is SDA. Only this driver can claim a second pin for SCL.
    scl_pin: int | None = Field(default=None, ge=0, le=48)
    # ADC counts at or below this bound mean a calibrated open circuit.
    open_max: int | None = Field(default=None, ge=0, lt=65535)

    @model_validator(mode="after")
    def valid(self) -> Self:
        if self.mode != "adc" and self.open_max is not None:
            raise ValueError("open_max applies only to ADC channels")
        if (self.mode == "shtc3") != (self.scl_pin is not None):
            raise ValueError("only SHTC3 needs scl_pin in addition to the SDA pin")
        return self


# Conservative subsets for MicroPython inputs. Avoid strap, flash, PSRAM and console pins.
# DHT and I2C also need output-capable pins. Treat carrier suitability as unverified.
ESP_PINS = {
    "esp32": {4, 13, 14, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33, 34, 35, 36, 39},
    "esp32-c3": {0, 1, 3, 4, 5, 6, 7, 10},
    "esp32-s3": {1, 2, *range(4, 19), 21},
}
_ADC1 = {
    "esp32": {32, 33, 34, 35, 36, 39},
    "esp32-c3": {0, 1, 3, 4},
    "esp32-s3": {1, 2, *range(4, 11)},
}


class Board(Spec):
    kind: Literal["pico", "esp32"]
    variant: Literal["esp32", "esp32-c3", "esp32-s3"] | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
        description="ESP32 only. An omitted variant selects classic ESP32.",
    )
    port: Port
    deployment: Literal["ram", "resident"] = "ram"
    uid: BoardUID
    channels: dict[Name, Channel] = Field(min_length=1, max_length=16)

    @property
    def profile(self) -> str:
        return self.variant or self.kind

    @model_validator(mode="after")
    def valid(self) -> Self:
        if ".." in self.port.split("/"):
            raise ValueError("use an absolute serial device under /dev")
        pins = [c.pin for c in self.channels.values()]
        pins.extend(c.scl_pin for c in self.channels.values() if c.scl_pin is not None)
        if len(set(pins)) != len(pins):
            raise ValueError("a pin can have only one channel")
        if self.kind == "pico" and self.variant is not None:
            raise ValueError("only ESP32 boards accept a variant")
        if self.kind == "pico" and (
            any(pin not in (*range(23), 26, 27, 28) for pin in pins)
            or any(c.mode == "adc" and c.pin not in (26, 27, 28) for c in self.channels.values())
        ):
            raise ValueError("use an exposed Pico pin, GP26 to GP28 for ADC")
        if self.kind == "esp32":
            for name, channel in self.channels.items():
                selected = {channel.pin}
                if channel.scl_pin is not None:
                    selected.add(channel.scl_pin)
                allowed = _ADC1 if channel.mode == "adc" else ESP_PINS
                needs_output = channel.mode in ("dht22", "shtc3")
                if not selected <= allowed[self.profile] or (
                    self.profile == "esp32" and needs_output and max(selected) >= 34
                ):
                    raise ValueError(
                        f"{name} needs a supported {self.profile} {channel.mode} pin. "
                        "Check the variant and carrier wiring"
                    )
        return self


class Model(Spec):
    tag: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}:[a-zA-Z0-9_.-]{1,64}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    allow_pull: bool = False
    require_gpu: bool = False
    max_tokens: int = Field(default=96, ge=1, le=512)

    @field_validator("tag")
    @classmethod
    def literal_tag(cls, value: str) -> str:
        if value.partition(":")[2] in (".", ".."):
            raise ValueError("use a named model tag")
        return value


HOST_INPUTS = {
    "uptime_s": "s",
    "memory_available_mib": "MiB",
    "load_1m": "1",
    "cpu_temperature_c": "Cel",
}


class ManagedOllama(Spec):
    """Executable and cache chosen locally by the owner, never by an agent program."""

    executable: str = Field(pattern=r"^/[^\x00-\x1f]+$", max_length=512)
    digest: Revision
    models_dir: str = Field(pattern=r"^/[^\x00-\x1f]+$", max_length=512)
    startup_timeout_s: int = Field(default=30, ge=1, le=120)
    min_free_mib: int = Field(default=0, ge=0, le=2**30)

    @field_validator("executable", "models_dir")
    @classmethod
    def exact_path(cls, value: str) -> str:
        if ".." in value.split("/"):
            raise ValueError("use an absolute path without parent references")
        return value


class Host(Spec):
    kind: Literal["linux", "jetson", "pi_zero_2w"]
    ollama_port: int = Field(default=11434, ge=1024, le=65535)
    models: dict[Name, Model] = Field(default_factory=dict, max_length=16)
    # Keep the inventory digest stable for existing installations.
    managed_ollama: ManagedOllama | None = Field(default=None, exclude_if=lambda v: v is None)


class InputLine(Spec):
    offset: int = Field(ge=0, le=1023)
    line_name: str = Field(min_length=1, max_length=64)
    active_low: bool = False


class Gpio(Spec):
    kind: Literal["gpio"]
    host: Name
    chip: Chip
    label: str = Field(min_length=1, max_length=64)
    channels: dict[Name, InputLine] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len({line.offset for line in self.channels.values()}) != len(self.channels):
            raise ValueError("register each GPIO offset once")
        return self


class Fixture(Spec):
    kind: Literal["fixture"]
    family: Name
    values: dict[Name, Scalar | None] = Field(min_length=1, max_length=32)


class Gateway(Spec):
    kind: Literal["gateway"]
    port: int = Field(ge=1024, le=65535)
    token_file: str = Field(pattern=r"^/.+", max_length=512)
    # Map public names to exact v0.5 fact producers.
    producers: dict[Name, Text] = Field(min_length=1, max_length=32)


class Peer(Spec):
    """A second fleet's fixed, read-only snapshot command over an owner-managed SSH alias."""

    kind: Literal["peer"]
    ssh_alias: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$")
    ssh_config: str = Field(pattern=r"^/.+", max_length=512)
    revision: Revision
    channels: dict[Name, Name] = Field(min_length=1, max_length=32)


class Adapter(Spec):
    """An installed, trusted JSON-in, JSON-out worker for other boards or runtimes."""

    kind: Literal["adapter"]
    executable: str = Field(pattern=r"^/.+", max_length=512)
    digest: Revision
    inputs: int = Field(ge=0, le=16)
    output: Literal["number", "boolean", "text"]
    fact_kind: Literal["measured", "computed", "inferred"]
    timeout_s: int = Field(default=10, ge=1, le=120)
    unit: Unit | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def numeric_unit(self) -> Self:
        if self.unit is not None and self.output != "number":
            raise ValueError("only a numeric sensor can declare a unit")
        return self


Device = Annotated[
    Board | Host | Fixture | Gateway | Peer | Gpio | Adapter, Field(discriminator="kind")
]


class Site(Spec):
    version: Literal[1]
    devices: dict[Name, Device] = Field(min_length=1, max_length=32)
    min_interval_s: int = Field(default=5, ge=1, le=86400)

    @model_validator(mode="after")
    def unique(self) -> Self:
        boards = [d for d in self.devices.values() if isinstance(d, Board)]
        if len({b.uid for b in boards}) != len(boards) or len({b.port for b in boards}) != len(
            boards
        ):
            raise ValueError("register each board and serial port once")
        pins: dict[tuple[int, str], str] = {}
        daemons: dict[int, ManagedOllama | None] = {}
        chips: set[str] = set()
        for device in self.devices.values():
            if isinstance(device, Gpio):
                if not isinstance(self.devices.get(device.host), Host):
                    raise ValueError("register the GPIO chip's Linux host")
                if device.chip in chips:
                    raise ValueError("register each GPIO chip once")
                chips.add(device.chip)
            if isinstance(device, Host):
                if device.managed_ollama and not device.models:
                    raise ValueError("register a model for the managed runtime")
                if device.models:
                    manager = daemons.setdefault(device.ollama_port, device.managed_ollama)
                    if manager != device.managed_ollama:
                        raise ValueError("use a dedicated port for each managed runtime")
                for model in device.models.values():
                    key = (device.ollama_port, model.tag)
                    if pins.setdefault(key, model.sha256) != model.sha256:
                        raise ValueError("conflicting pins for a local model tag")
        return self

    def inventory(self) -> Obj:
        devices: Obj = {}
        for name, device in self.devices.items():
            if isinstance(device, Board):
                devices[name] = {
                    "kind": device.kind,
                    "deployment": device.deployment,
                    "channels": {key: channel.mode for key, channel in device.channels.items()},
                }
                if device.kind == "esp32":
                    devices[name]["variant"] = device.profile
            elif isinstance(device, Gateway):
                devices[name] = {"kind": device.kind, "channels": list(device.producers)}
            elif isinstance(device, Gpio):
                devices[name] = {
                    "kind": device.kind,
                    "host": device.host,
                    "channels": dict.fromkeys(device.channels, "digital"),
                }
            elif isinstance(device, Peer):
                devices[name] = {
                    "kind": device.kind,
                    "channels": list(device.channels),
                    "revision": device.revision,
                }
            elif isinstance(device, Adapter):
                devices[name] = device.model_dump(exclude={"executable"})
            elif isinstance(device, Host):
                devices[name] = device.model_dump(exclude={"ollama_port", "managed_ollama"}) | {
                    "channels": HOST_INPUTS
                }
                if device.managed_ollama:
                    devices[name]["managed_ollama"] = device.managed_ollama.model_dump(
                        exclude={"executable", "models_dir"}
                    )
            else:
                devices[name] = {
                    "kind": device.kind,
                    "family": device.family,
                    "channels": list(device.values),
                }
        return {"devices": devices, "min_interval_s": self.min_interval_s}


class Read(Spec):
    op: Literal["read"]
    device: Name
    channel: Name
    samples: Literal[1, 3, 5, 7, 9] = 1
    metric: Literal["temperature", "humidity"] | None = None


class Scale(Spec):
    op: Literal["scale"]
    source: Name
    factor: Number
    offset: Number = 0
    unit: Unit


class DryIndex(Spec):
    """A two-point calibration of unsigned 16-bit ADC counts."""

    op: Literal["dry_index"]
    source: Name
    wet: int = Field(ge=0, le=65535)
    dry: int = Field(ge=0, le=65535)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if self.wet == self.dry:
            raise ValueError("choose distinct wet and dry counts")
        return self


class Threshold(Spec):
    op: Literal["threshold"]
    source: Name
    test: Literal["above", "below"]
    value: Number


class Classify(Spec):
    """A portable, linear binary classifier. Scores are margins, not probabilities."""

    op: Literal["classify"]
    device: Name
    inputs: Refs = Field(min_length=1)
    weights: list[Number] = Field(min_length=1, max_length=16)
    bias: Number
    positive: Name
    negative: Name


class Check(Spec):
    inputs: dict[Name, Scalar] = Field(max_length=16)
    expected: Name


class Generate(Spec):
    op: Literal["generate"]
    device: Name
    model: Name
    instruction: Text
    inputs: Refs
    choices: list[Name] | None = Field(default=None, min_length=2, max_length=16)
    checks: list[Check] = Field(default_factory=list[Check], max_length=8)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if self.choices and len(set(self.choices)) != len(self.choices):
            raise ValueError("use distinct model choices")
        for check in self.checks:
            if (
                set(check.inputs) != set(self.inputs)
                or not self.choices
                or check.expected not in self.choices
            ):
                raise ValueError("each check needs every named input and an expected choice")
        return self


class Invoke(Spec):
    op: Literal["invoke"]
    device: Name
    inputs: Refs


Step = Annotated[
    Read | Scale | DryIndex | Threshold | Classify | Generate | Invoke, Field(discriminator="op")
]


def sources(step: Step) -> list[str]:
    if isinstance(step, Read):
        return []
    if isinstance(step, Scale | DryIndex | Threshold):
        return [step.source]
    return step.inputs


class BindingError(ValueError):
    """Graph errors contain only validated step names, registered names and limits."""


class Program(Spec):
    version: Literal[1]
    name: Name
    interval_s: int = Field(ge=1, le=86400)
    max_age_s: int = Field(default=60, ge=1, le=3600)
    steps: dict[Name, Step] = Field(min_length=1, max_length=32)

    def order(self, site: Site) -> list[str]:
        """Compile a deterministic topological order and reject invalid bindings before I/O."""
        if (
            any(
                isinstance(d, Board)
                and any(c.mode in ("dht22", "shtc3") for c in d.channels.values())
                for d in site.devices.values()
            )
            and site.min_interval_s < 2
        ):
            raise BindingError("set min_interval_s to at least 2 for DHT22 and SHTC3")
        if self.interval_s < site.min_interval_s:
            raise BindingError(f"interval_s must be at least {site.min_interval_s}")
        for name, step in self.steps.items():
            if len(set(sources(step))) != len(sources(step)):
                raise BindingError(f"{name}: use distinct input names")
            missing = set(sources(step)) - self.steps.keys()
            if missing:
                raise BindingError(f"{name}: missing inputs {sorted(missing)}")
            if isinstance(step, Scale | DryIndex | Threshold):
                continue
            device = site.devices.get(step.device)
            if device is None:
                raise BindingError(f"{name}: unknown device {step.device}")
            if isinstance(step, Read):
                if isinstance(device, Board) and step.channel in device.channels:
                    mode = device.channels[step.channel].mode
                    if (mode in ("dht22", "shtc3")) != (step.metric is not None):
                        raise BindingError(
                            f"{name}: DHT22 and SHTC3 need a metric, other inputs do not"
                        )
                    if mode != "adc" and step.samples != 1:
                        raise BindingError(f"{name}: multiple samples require ADC")
                elif (
                    (isinstance(device, Host) and step.channel in HOST_INPUTS)
                    or (isinstance(device, Fixture) and step.channel in device.values)
                    or (isinstance(device, Gateway) and step.channel in device.producers)
                    or (isinstance(device, Peer) and step.channel in device.channels)
                    or (isinstance(device, Gpio) and step.channel in device.channels)
                ):
                    if step.metric or step.samples != 1:
                        raise BindingError(f"{name}: use a single published reading")
                else:
                    raise BindingError(f"{name}: device has no such input")
            elif isinstance(step, Invoke):
                if not isinstance(device, Adapter) or device.inputs != len(step.inputs):
                    raise BindingError(f"{name}: check adapter type and input count")
            elif not isinstance(device, Host):
                raise BindingError(f"{name}: model needs a Linux or Jetson host")
            elif isinstance(step, Generate):
                if step.model not in device.models:
                    raise BindingError(f"{name}: unregistered model")
            elif len(step.weights) != len(step.inputs) or step.positive == step.negative:
                raise BindingError(f"{name}: give each input one weight and use distinct labels")
        pending = set(self.steps)
        result: list[str] = []
        while pending:
            ready = sorted(n for n in pending if not pending.intersection(sources(self.steps[n])))
            if not ready:
                raise BindingError(f"cyclic dependencies among {sorted(pending)}")
            result.extend(ready)
            pending.difference_update(ready)
        non_numeric: set[str] = set()
        for name in result:
            step = self.steps[name]
            if isinstance(
                step, Scale | DryIndex | Threshold | Classify
            ) and non_numeric.intersection(sources(step)):
                raise BindingError(f"{name}: expected numeric inputs")
            if isinstance(step, Generate | Threshold | Classify):
                non_numeric.add(name)
            elif isinstance(step, Read | Invoke):
                device = site.devices[step.device]
                if isinstance(step, Read):
                    if isinstance(device, Gpio):
                        non_numeric.add(name)
                    if (
                        isinstance(device, Board)
                        and device.channels[step.channel].mode == "digital"
                    ):
                        non_numeric.add(name)
                    if isinstance(device, Fixture) and isinstance(
                        device.values[step.channel], bool | str
                    ):
                        non_numeric.add(name)
                elif isinstance(device, Adapter) and device.output != "number":
                    non_numeric.add(name)
        return result


def fingerprint(obj: Obj) -> str:
    return digest(canonical_json(obj))


def _unique(pairs: list[tuple[str, Any]]) -> Obj:
    obj: Obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON field")
        obj[key] = value
    return obj


def decode(raw: bytes) -> Obj:
    if len(raw) > 131072:
        raise ValueError("expected at most 128 KiB of JSON")
    try:
        result: object = json.loads(raw, object_pairs_hook=_unique)
    except (RecursionError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("expected valid JSON") from error
    if not isinstance(result, dict):
        raise ValueError("expected a JSON object")
    return cast(Obj, result)


def explain(error: ValidationError) -> str:
    return " | ".join(".".join(map(str, e["loc"])) + " " + e["msg"] for e in error.errors()[:4])
