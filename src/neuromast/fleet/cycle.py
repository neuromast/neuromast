"""Run a graph once. No input may silently fall back to an earlier cycle."""

import asyncio
import os
import termios
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from neuromast.gateway.times import iso, parse_iso, system_clock

from . import boards, freshness, gpio, peers, process
from .managed import ManagedError, Runtimes
from .models import Ollama, UnconfirmedGPU, classify
from .plan import Plan, declared_unit, is_adc_count
from .schema import (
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
    Read,
    Replay,
    Scale,
    Step,
    Threshold,
    fingerprint,
    sources,
)
from .thermal import cpu_temperature_files


class Unavailable(Exception):
    """A short, safe, actionable reason, never raw device or model text."""


async def _observe(gateway: Gateway) -> Obj:
    # A small sensor host can sample independently without loading the gateway client.
    from neuromast.client import Client, Options
    from neuromast.errors import NeuromastError
    from neuromast.wiring import read_token

    options = Options(
        url=f"http://127.0.0.1:{gateway.port}",
        token=read_token(Path(gateway.token_file)),
        timeout_s=10,
    )
    try:
        async with asyncio.timeout(15), Client(options) as client:
            facts = await client.observe()
    except (ExceptionGroup, NeuromastError) as error:
        raise Unavailable("gateway_unavailable") from error
    result: Obj = {}
    for fact in facts:
        key = str(fact.get("producer"))
        if key in gateway.producers.values():
            result[key] = fact if key not in result else None
    return result


def _number(value: object) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool) and -1e12 <= value <= 1e12:
        return float(value)
    raise Unavailable("expected_finite_number")


def _invalidate(fact: Obj, reason: str) -> None:
    fact.update(state="unknown", value=None, reason=reason)


def cpu_temperature(root: Path) -> float:
    """Use an explicitly labelled CPU zone. A generic thermal zone may be a battery."""
    for path in cpu_temperature_files(root):
        try:
            value = int(path.read_text()) / 1000
            if -40 <= value <= 150:
                return value
        except (OSError, ValueError):
            continue
    raise Unavailable("cpu_temperature_unavailable")


def host_read(channel: str) -> float:
    if channel == "cpu_temperature_c":
        return cpu_temperature(Path("/sys/class/thermal"))
    if channel == "load_1m":
        return os.getloadavg()[0]
    if channel == "uptime_s":
        return float(Path("/proc/uptime").read_text().partition(" ")[0])
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return float(line.split()[1]) / 1024
    raise Unavailable("memory_counter_unavailable")


class Cycle:
    def __init__(self, plan: Plan, current: Callable[[], bool]) -> None:
        self.plan = plan
        self.current = current
        self.devices = plan.site.devices
        self.cache: dict[str, tuple[int, Obj | None]] = {}
        self.facts: Obj = {}
        self.clock = freshness.SampleClock()
        self.work_ms: dict[str, int] = {}
        self.checks: list[Obj] = []
        self.runtimes: Runtimes | None = None
        self.ttl_ms = plan.program.max_age_s * 1000

    def _client(self, host: Host) -> Ollama:
        if host.managed_ollama is None:
            return Ollama(host.ollama_port, current=self.current)
        if self.runtimes is None:
            raise Unavailable("managed_runtime_requires_approved_cycle")
        return self.runtimes.client(host)

    def _model_inputs(self, step: Generate, values: Mapping[str, object], *, live: bool) -> Obj:
        """Serialize only selected values and their units, using the same shape for checks."""
        inputs: Obj = {}
        for name in step.inputs:
            source = self.plan.program.steps[name]
            value = values[name]
            unit = self.facts[name].get("unit") if live else declared_unit(self.plan.site, source)
            # Check numbers are floats. The board reports integer ADC counts and
            # may report whole temperatures or humidity as integers too.
            if step.checks and isinstance(source, Read):
                if source.metric and type(value) is int:
                    value = float(value)
                elif (
                    isinstance(value, float)
                    and value.is_integer()
                    and is_adc_count(self.plan.site, source)
                ):
                    value = int(value)
            inputs[name] = {"value": value}
            if unit is not None:
                inputs[name]["unit"] = unit
        return inputs

    def prepare(self) -> None:
        """Fetch allowed missing weights before taking any time-sensitive samples."""
        seen: set[tuple[int, str]] = set()
        for name in self.plan.order:
            step = self.plan.program.steps[name]
            if isinstance(step, Read):
                source = self.devices[step.device]
                if isinstance(source, Gpio):
                    source = self.devices[source.host]
                if isinstance(source, Host):
                    self._check_host(source)
            if isinstance(step, Classify | Generate):
                host = self.devices[step.device]
                assert isinstance(host, Host)
                self._check_host(host)
                if isinstance(step, Generate):
                    model = host.models[step.model]
                    client = self._client(host)
                    target = (host.ollama_port, model.tag)
                    if target not in seen:
                        if not self.current():
                            raise Unavailable("stopped")
                        try:
                            client.verify(model, deploy=True)
                        except ManagedError as error:
                            raise Unavailable(str(error)) from error
                        except (ValueError, OSError) as error:
                            raise Unavailable(
                                f"{name}: check local Ollama, model pin and pull policy"
                            ) from error
                        seen.add(target)
                    for index, check in enumerate(step.checks):
                        if not self.current():
                            raise Unavailable("stopped")
                        test_inputs = self._model_inputs(step, check.inputs, live=False)
                        try:
                            label = client.generate(model, step, test_inputs).value
                        except UnconfirmedGPU as error:
                            raise Unavailable(f"{name}: gpu_allocation_unconfirmed") from error
                        except ManagedError as error:
                            raise Unavailable(str(error)) from error
                        except (ValueError, OSError) as error:
                            raise Unavailable(
                                f"{name}: model check {index + 1} unavailable"
                            ) from error
                        self.checks.append(
                            {
                                "step": name,
                                "case": index + 1,
                                "expected": check.expected,
                                "actual": label,
                                "passed": label == check.expected,
                            }
                        )
                        if label != check.expected:
                            raise Unavailable(f"{name}: model check {index + 1} failed")

        for key, script in self.plan.scripts.items():
            board = self.devices[key]
            if isinstance(board, Board) and board.deployment == "resident":
                if not self.current():
                    raise Unavailable("stopped")
                try:
                    boards.install(board, script)
                except (ValueError, OSError) as error:
                    raise Unavailable(f"{key}: check REPL, UID, main.py and free space") from error

    @staticmethod
    def _check_host(host: Host) -> None:
        if host.kind != "linux" and not boards.host_info()[host.kind]:
            raise Unavailable("run_on_registered_" + host.kind)

    def _read(self, ref: str, step: Read, fact: Obj) -> object:
        device = self.devices[step.device]
        if isinstance(device, Fixture):
            fact["simulated"] = True
            return device.values[step.channel]
        if isinstance(device, Host):
            self._check_host(device)
            return _number(host_read(step.channel))
        assert isinstance(device, Board | Gateway | Peer | Gpio)
        if step.device not in self.cache:
            start = system_clock()
            self.cache[step.device] = (start, None)
            if isinstance(device, Board):
                data = boards.sample(
                    device, self.plan.scripts[step.device], step.device, self.plan.program
                )
            elif isinstance(device, Gpio):
                host = self.devices[device.host]
                assert isinstance(host, Host)
                self._check_host(host)
                try:
                    data = gpio.sample(device, step.device, self.plan.program)
                except (OSError, ValueError) as error:
                    raise Unavailable("check_gpio_identity_permissions_and_line_use") from error
            elif isinstance(device, Peer):
                try:
                    data = peers.fetch(device)
                except (OSError, ValueError) as error:
                    raise Unavailable("check_peer_connection_and_revision") from error
            else:
                data = asyncio.run(_observe(device))
            self.cache[step.device] = (start, data)
        start, data = self.cache[step.device]
        if data is None:
            raise Unavailable("device_unavailable")
        if isinstance(device, Gpio):
            fact.update(observed=iso(start), valid_until=iso(start + self.ttl_ms))
            return data[step.channel]
        if isinstance(device, Board):
            fact.update(observed=iso(start), valid_until=iso(start + self.ttl_ms))
            try:
                return boards.checked_value(device, step, data.get(ref))
            except ValueError as error:
                raise Unavailable(str(error)) from error

        if isinstance(device, Peer):
            source = device.channels[step.channel]
            fact.update(peer_revision=device.revision, producer=source)
        else:
            source = device.producers[step.channel]
        reading: Obj | None = data.get(source)
        if reading and isinstance(device, Peer):
            # A peer can age a sample to unknown before this poll. Keep its original window.
            fact.update(simulated=reading["simulated"], kind=reading["kind"])
            self._copy_sample_metadata(fact, reading)
        if not reading or reading.get("state") != "fresh":
            raise Unavailable(device.kind + "_fact_not_fresh")
        value = reading.get("value")
        if isinstance(value, str) and len(value) > 512:
            raise Unavailable("expected_scalar")
        if not isinstance(value, str | bool):
            value = _number(value)
        if isinstance(device, Gateway):
            self._copy_sample_metadata(fact, reading)
            fact.update(
                producer=source,
                kind=reading["kind"],
                simulated=reading.get("simulated") is True,
            )
        return value

    def _copy_sample_metadata(self, fact: Obj, reading: Obj) -> None:
        observed = parse_iso(str(reading.get("observed")))
        expiry = min(parse_iso(str(reading.get("valid_until"))), observed + self.ttl_ms)
        fact.update(observed=iso(observed), valid_until=iso(expiry))
        if reading.get("unit") is not None:
            fact["unit"] = reading["unit"]

    def _evaluate(self, ref: str, step: Step, fact: Obj, values: Obj) -> object:
        if isinstance(step, Read):
            return self._read(ref, step, fact)
        if isinstance(step, Scale):
            return _number(_number(values[step.source]) * step.factor + step.offset)
        if isinstance(step, DryIndex):
            raw = _number(values[step.source])
            if not raw.is_integer() or not 0 <= raw <= 65535:
                raise Unavailable("expected_adc_count")
            # Keep integer endpoints until the division. A rounded multiplier plus a
            # rounded offset can trigger a strict threshold at exact equality.
            return 100 * (int(raw) - step.wet) / (step.dry - step.wet)
        if isinstance(step, Threshold):
            number = _number(values[step.source])
            return number > step.value if step.test == "above" else number < step.value
        device = self.devices[step.device]
        if isinstance(step, Invoke):
            assert isinstance(device, Adapter)
            return process.invoke(device, values)
        assert isinstance(device, Host)
        if isinstance(step, Classify):
            self._check_host(device)
            fact["model"] = fingerprint(step.model_dump())
            return classify(step, [_number(values[n]) for n in step.inputs])
        self._check_host(device)
        model = device.models[step.model]
        fact.update(model="sha256:" + model.sha256, tag=model.tag, use="advisory")
        inputs = self._model_inputs(step, values, live=True)
        client = self._client(device)
        try:
            generation = client.generate(model, step, inputs)
        except UnconfirmedGPU as error:
            raise Unavailable("gpu_allocation_unconfirmed") from error
        fact["gpu_bytes"] = generation.gpu_bytes
        return generation.value

    def run(self) -> Obj:
        for ref in self.plan.order:
            if not self.current():
                raise Unavailable("stopped")
            step = self.plan.program.steps[ref]
            now = system_clock()
            self.clock.age(self.facts, now)
            inputs: list[Obj] = [self.facts[n] for n in sources(step)]
            expires = min((parse_iso(i["valid_until"]) for i in inputs), default=now + self.ttl_ms)
            kind = (
                "measured"
                if isinstance(step, Read)
                else "inferred"
                if isinstance(step, Generate | Classify)
                else "computed"
            )
            fact: Obj = {
                "kind": kind,
                "state": "fresh",
                "observed": iso(now),
                "valid_until": iso(expires),
                "inputs": sources(step),
                "simulated": any(i["simulated"] for i in inputs),
            }
            if not isinstance(step, Scale | DryIndex | Threshold):
                fact["device"] = step.device
            if (unit := declared_unit(self.plan.site, step)) is not None:
                fact["unit"] = unit
            if isinstance(step, Invoke):
                adapter = self.devices[step.device]
                assert isinstance(adapter, Adapter)
                fact.update(kind=adapter.fact_kind, adapter=adapter.digest)
            if any(i["state"] != "fresh" for i in inputs):
                _invalidate(fact, "input_unavailable")
            else:
                values = {n: self.facts[n]["value"] for n in sources(step)}
                began = time.monotonic_ns()
                try:
                    fact["value"] = self._evaluate(ref, step, fact, values)
                    if fact["value"] is None:
                        _invalidate(fact, "missing_reading")
                except (Unavailable, ManagedError) as error:
                    _invalidate(fact, str(error))
                except TimeoutError:
                    _invalidate(fact, "timeout")
                except (OSError, EOFError, termios.error, ValueError, OverflowError, KeyError):
                    _invalidate(
                        fact,
                        {
                            "read": "check_device_identity_and_link",
                            "generate": "check_local_model_and_digest",
                            "invoke": "check_adapter_and_digest",
                        }.get(step.op, "invalid_result"),
                    )
                finally:
                    self.work_ms[ref] = (time.monotonic_ns() - began) // 1_000_000
            self.facts[ref] = fact
        self.clock.age(self.facts, system_clock())
        return self.facts


class Offline(Cycle):
    """Run only pure graph operations. No preparation, drivers or external model calls."""

    def __init__(self, plan: Plan, replay: Replay):
        super().__init__(plan, lambda: True)
        refs = {name for name, step in plan.program.steps.items() if isinstance(step, Read)}
        # A registered zero-input sensor can stand in for a read. Supplying its
        # sample remains optional for existing clients. Never inject computed outputs.
        self.sensors = {
            name: adapter
            for name, step in plan.program.steps.items()
            if isinstance(step, Invoke)
            and not step.inputs
            and isinstance(adapter := self.devices[step.device], Adapter)
            and adapter.fact_kind == "measured"
        }
        keys = replay.readings.keys()
        if not refs <= keys or keys - refs - self.sensors.keys():
            extra = f", optional sensors {sorted(self.sensors)}" if self.sensors else ""
            raise ValueError(
                f"provide exactly {sorted(refs)} as readings{extra}, use null for a loss"
            )
        self.readings = replay.readings

    def prepare(self) -> None:
        raise ValueError("offline replay cannot prepare devices")

    def _evaluate(self, ref: str, step: Step, fact: Obj, values: Obj) -> object:
        fact["simulated"] = True
        if isinstance(step, Scale | DryIndex | Threshold):
            return super()._evaluate(ref, step, fact, values)
        if isinstance(step, Classify):
            fact["model"] = fingerprint(step.model_dump())
            return classify(step, [_number(values[n]) for n in step.inputs])
        if ref in self.sensors and ref in self.readings:
            sensor = self.sensors[ref]
            value = self.readings[ref]
            if value is None:
                return None
            try:
                return process.checked_value(sensor, value)
            except ValueError as error:
                raise Unavailable("expected_" + sensor.output + "_sample") from error
        if isinstance(step, Read):
            value = self.readings[ref]
            device = self.devices[step.device]
            if value is None:
                return None
            if isinstance(device, Gpio) and type(value) is not bool:
                raise Unavailable("expected_digital_input")
            if isinstance(device, Board):
                if (
                    device.channels[step.channel].mode == "adc"
                    and isinstance(value, float)
                    and value.is_integer()
                ):
                    value = int(value)
                try:
                    return boards.checked_value(device, step, value)
                except ValueError as error:
                    raise Unavailable(str(error)) from error
            if isinstance(device, Host):
                return _number(value)
            return value
        raise Unavailable("not_run_in_replay")
