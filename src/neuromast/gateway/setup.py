"""Commissioning over owner-discovered links and read-only device operations."""

from collections.abc import Mapping
from dataclasses import asdict
from statistics import mean
from typing import Any, TypedDict, cast

from ..contract.messages import Result
from ..contract.ticks import diff
from .driver_host import DriverHost, Link
from .journal import Journal, Record
from .records import Grant, errors, record_digest, refusal
from .state import WorldState

LABELS = ("dry", "moist")
MIN_SAMPLES = 2
MAX_SAMPLES = 16
READ_RETRY_MS = 1000
BINDINGS = ("serial/nm05", "tcp/nm05", "stdio/nm05", "mqtt/nm05")
PROBE_BOUNDARY = "setup_probe_boundary"


class SampleIdentity(TypedDict):
    boot: str
    seq: int
    tick: int


class Commissioning:
    """Check an installation and keep its commissioning records in the gateway journal."""

    def __init__(self, journal: Journal, drivers: DriverHost, state: WorldState) -> None:
        self.journal = journal
        self.drivers = drivers
        self.state = state

    def call(self, grant: Grant, params: Mapping[str, object]) -> Mapping[str, object]:
        action = cast(str, params["action"])
        thing = cast(str, params.get("thing", ""))
        links = {
            ident: link
            for ident, link in self.drivers.links.items()
            if link.description["nm:site"]["installation"] in grant["subjects"]
            or _visible_refs(link, grant)
        }
        if action == "candidates":
            body = {"candidates": self._candidates(links)}
        elif action == "status":
            body = {
                "things": [
                    self._status(ident, link, grant)
                    for ident, link in links.items()
                    if not thing or ident == thing
                ]
            }
        elif thing not in links:
            body = {"refused": refusal("denied", "after_owner", field="thing", bound="console")}
        elif action == "check":
            body = self._check(thing, links[thing], cast(str, params.get("step", "health")))
        else:
            ref = cast(str, params.get("ref", ""))
            link = links[thing]
            if ref in _visible_refs(link, grant):
                body = self.calibrate(action, thing, link, ref, params)
            else:
                body = {"refused": refusal("denied", "after_owner", field="ref")}
        result = {"action": action, "journal_rev": self.journal.head()} | body
        return result | {"thing": thing} if thing and action != "status" else result

    def _candidates(self, links: Mapping[str, Link]) -> list[dict[str, object]]:
        candidates: dict[tuple[str, str], dict[str, object]] = {}
        for (binding, locator), probe in self.drivers.discovery.items():
            if (
                not locator
                or binding not in BINDINGS
                or errors(probe, "methods.schema.json", "describe.probe_result")
            ):
                continue
            if probe["paired"] is True and probe.get("thing") not in links:
                continue
            candidates[binding, locator] = dict(probe) | {
                "locator": locator,
                "binding": binding,
                "where": "console",
            }
        for thing, link in links.items():
            desc = link.description
            site = desc["nm:site"]
            if "fw" not in site:
                continue
            locator = site.get("locator") or desc["base"]
            binding = site["binding"]
            candidates[binding, locator] = {
                "locator": locator,
                "binding": binding,
                "where": "console",
                "model": desc["version"]["model"],
                "fw": site["fw"],
                "paired": True,
                "thing": thing,
            }
        return list(candidates.values())

    def note_stop(self, thing: str, link: Link, params: Mapping[str, object]) -> None:
        """Record an authenticated local stop report, separately from a remote stop receipt."""
        if params.get("kind") != "stop" or params.get("latched") is not True:
            return
        if errors(params, "methods.schema.json", "event.params"):
            return
        domains = _domains(link)
        scope = str(params["scope"])
        installation = _installation_digest(link)
        for domain in sorted(domains if scope == "all" else domains & {scope}):
            self._record(
                "setup_stop",
                f"{thing}/{domain}",
                {
                    "installation": installation,
                    "boot": link.session.boot,
                    "rev": params["rev"],
                },
            )

    def calibrations(self, thing: str, link: Link, grant: Grant) -> list[dict[str, str]]:
        """The same grant-filtered readback for setup and read-only discovery."""
        return [
            {"ref": ref, "cal": self.state.calibration(f"{thing}/{ref}") or "none"}
            for ref in _visible_refs(link, grant)
        ]

    def _status(self, thing: str, link: Link, grant: Grant) -> dict[str, object]:
        cal = self.calibrations(thing, link, grant)
        refs = {item["ref"] for item in cal}
        stop_tested = bool(_domains(link)) and self._passed(thing, link, "stop_seen")
        state, next_step = "paired", "check wiring"
        if self._passed(thing, link, "wiring"):
            next_step = "check health"
            if self._passed(thing, link, "health"):
                state = "checked"
                if any(item["cal"] != "none" for item in cal):
                    state = "calibrated"
                if _domains(link) and not stop_tested:
                    next_step = "press the local stop and check stop_seen"
                elif "soil_raw" in refs and self.state.calibration(f"{thing}/soil_raw") is None:
                    next_step = "collect dry and moist references"
                else:
                    state, next_step = "ready", "none"
        return {
            "thing": thing,
            "state": state,
            "stop_tested": stop_tested,
            "cal": cal,
            "next": next_step,
        }

    def _passed(self, thing: str, link: Link, step: str) -> bool:
        entry = self.journal.last("setup_check", f"{thing}/{step}")
        return (
            entry is not None
            and entry.body["installation"] == _installation_digest(link)
            and (step == "wiring" or entry.body.get("boot") == link.session.boot)
            and entry.body.get("passed") is True
        )

    def _check(self, thing: str, link: Link, step: str) -> dict[str, object]:
        result = self._check_inhibited(thing, link, step)
        self._record(
            "setup_check",
            f"{thing}/{step}",
            {
                "installation": _installation_digest(link),
                "boot": link.session.boot,
                "passed": False,
            }
            | result,
        )
        return result

    def _check_inhibited(self, thing: str, link: Link, step: str) -> dict[str, object]:
        health = self._health_report(thing, link)
        if health is None:
            return _unavailable_health()
        domains = _domains(link)
        if not _outputs_inhibited(health, domains):
            return _stop_required()
        if step == "wiring":
            findings = _wiring(link)
        elif step == "health":
            findings = self._health(thing, link, health)
            checked = self._health_report(thing, link)
            if checked is None or checked.result["boot"] != health.result["boot"]:
                return _unavailable_health()
            if checked.result["rev"] != health.result["rev"] or not _outputs_inhibited(
                checked, domains
            ):
                return _stop_required()
        else:
            findings = self._stop_seen(thing, link)
        passed = all(item["severity"] == "ok" for item in findings)
        return {"step": step, "passed": passed, "outputs_inhibited": True, "findings": findings}

    def _health_report(self, thing: str, link: Link) -> Result | None:
        health = self.drivers.call(thing, "health", {})
        if (
            not isinstance(health, Result)
            or errors(health.result, "methods.schema.json", "health.result")
            or health.result["boot"] != link.session.boot
        ):
            return None
        return health

    def _health(self, thing: str, link: Link, health: Result) -> list[dict[str, str]]:
        props: dict[str, Any] = link.description.get("properties", {})
        refs = [
            ref for ref, prop in props.items() if prop.get("nm:type") not in ("detect", "capture")
        ]
        findings: list[dict[str, str]] = []
        if len(refs) != len(props):
            findings.append(_finding("vision", False, "Check camera capabilities at the console."))
        expected_fw = link.description["nm:site"].get("fw")
        if expected_fw and health.result["fw"] != expected_fw:
            findings.append(
                _finding("firmware", False, "The firmware differs from the installation.")
            )
        if health.result["faults"]:
            findings.append(_finding("device_faults", False, "The device reports faults."))
        if refs:
            read = self._read(
                thing,
                link,
                refs,
                cast(str, health.result["boot"]),
                cast(int, health.result["tick"]),
            )
            if read is None or read[0].get("claims") or read[0].get("captures"):
                findings.append(
                    _finding("read", False, "No valid sample for all requested inputs.")
                )
            elif read[0].get("unknown"):
                findings.append(_finding("read", False, "One or more inputs are unknown."))
        return findings or [_finding("health", True, "Device health and property reads passed.")]

    def _stop_seen(self, thing: str, link: Link) -> list[dict[str, str]]:
        missing: list[str] = []
        installation = _installation_digest(link)
        for domain in sorted(_domains(link)):
            entry = self.journal.last("setup_stop", f"{thing}/{domain}")
            if (
                entry is None
                or entry.body.get("installation") != installation
                or entry.body["boot"] != link.session.boot
            ):
                missing.append(domain)
        if missing:
            return [
                _finding(
                    "local_stop", False, "Press the local stop for " + ", ".join(missing) + "."
                )
            ]
        return [_finding("local_stop", True, "All installed stop domains reported a local latch.")]

    def calibrate(
        self,
        action: str,
        thing: str,
        link: Link,
        ref: str,
        params: Mapping[str, object],
    ) -> dict[str, object]:
        """Apply a calibration action on a ref already authorised by the caller."""
        prop = link.description["properties"][ref]
        if (
            ref != "soil_raw"
            or prop.get("nm:type") != "measure"
            or prop.get("nm:kind") != "measured"
        ):
            return {"refused": refusal("unsupported", "never", field="ref", value=ref)}

        source = f"{thing}/{ref}"
        previous = self.journal.last("calibration", source)
        cutoff = previous.body.get("points_after", previous.rev) if previous is not None else 0
        replaced = previous is not None and previous.body.get("reason") == "probe_replaced"
        boundary: Mapping[str, object] | None = None
        if replaced:
            entry = self.journal.last(PROBE_BOUNDARY, source)
            if entry is not None and entry.rev > cutoff:
                cutoff, boundary = entry.rev, entry.body
            else:
                # With no verified boundary, existing batches cannot prove freshness.
                cutoff, boundary = self.journal.head(), {}
        batches = {
            e.body["label"]: e.body
            for e in self.journal.entries(cutoff, kinds=("calibration_point",), key=source)
        }
        points: dict[str, list[float]] = {
            label: batch["samples"] for label, batch in batches.items() if "observations" in batch
        }
        if action == "calibrate_point":
            label = cast(str, params["label"])
            repeat = cast(int, params.get("repeat", MIN_SAMPLES))
            return self._point(thing, link, ref, source, label, repeat, points, boundary)
        cal = self.state.calibration(source)
        suspended = self.calibration_suspensions(source, cal)
        if action == "calibrate_commit":
            return self._commit(ref, source, points, cutoff, suspended)
        if action == "probe_replaced":
            health = self._health_report(thing, link)
            stamp = {k: health.result[k] for k in ("boot", "tick")} if health is not None else {}
            affected: list[str] = []
            if batches or stamp != boundary:
                records = list(suspended)
                if stamp:
                    records.append((PROBE_BOUNDARY, source, stamp))
                affected = self.state.void_calibration(source, "probe_replaced", records)
            return {
                "ref": ref,
                "voided_cal": cal or "none",
                "affected_facts": affected,
                "suspended_rules": [key for _, key, _ in suspended],
            }
        return {"refused": refusal("unsupported", "never", field="action", value=action)}

    def _point(
        self,
        thing: str,
        link: Link,
        ref: str,
        source: str,
        label: str,
        repeat: int,
        points: dict[str, list[float]],
        boundary: Mapping[str, object] | None,
    ) -> dict[str, object]:
        if label not in LABELS:
            return {
                "refused": refusal(
                    "out_of_range", "never", field="label", value=label, bound=list(LABELS)
                )
            }
        if not 1 <= repeat <= MAX_SAMPLES:
            return {
                "refused": refusal(
                    "out_of_range", "never", field="repeat", value=repeat, bound=MAX_SAMPLES
                )
            }
        health = self._health_report(thing, link)
        if health is None:
            return _unavailable_health()
        boot = cast(str, health.result["boot"])
        tick = cast(int, health.result["tick"])
        replacement_tick: int | None = None
        if boundary is not None and not points:
            if boundary.get("boot") == boot:
                replacement_tick = cast(int, boundary["tick"])
            # If there was no health reply or the comparison has aged out of the
            # tick window, use the current health tick as a conservative boundary.
            if not boundary or (replacement_tick is not None and diff(tick, replacement_tick) < 0):
                self._record(PROBE_BOUNDARY, source, {"boot": boot, "tick": tick})
                replacement_tick = tick
        samples: list[float] = []
        observations: list[SampleIdentity] = []
        for _ in range(repeat):
            read = self._read(thing, link, [ref], boot, tick, newer_than=replacement_tick)
            if read is None or not read[0]["pack"]:
                return {
                    "refused": refusal(
                        "unavailable", "later", field="ref", value=ref, retry_after_ms=READ_RETRY_MS
                    )
                }
            sample, identity = read
            value: object = sample["pack"][0].get("v")
            if not isinstance(value, int | float) or isinstance(value, bool):
                return {"refused": refusal("bad_unit", "never", field="ref", value=ref)}
            if not 0 < value <= 65535:
                return {
                    "refused": refusal(
                        "fault", "later", field="ref", value=ref, retry_after_ms=READ_RETRY_MS
                    )
                }
            samples.append(value)
            observations.append(identity)
            tick = identity["tick"]
        self.journal.append(
            "calibration_point",
            {"label": label, "samples": samples, "observations": observations},
            key=source,
        )
        points[label] = samples
        return {
            "ref": ref,
            "label": label,
            "samples": samples,
            "mean": mean(samples),
            "spread": max(samples) - min(samples),
            "points_collected": len(points),
        }

    def _commit(
        self,
        ref: str,
        source: str,
        points: dict[str, list[float]],
        cutoff: int,
        suspended: list[Record],
    ) -> dict[str, object]:
        reply: dict[str, object] = {"ref": ref, "points": len(points)}
        if not points:
            latest = self.journal.last("calibration", source)
            if latest is not None and "setup_points" in latest.body:
                return reply | {
                    "committed": True,
                    "points": latest.body["setup_points"],
                    "cal": latest.body["cal"],
                }
        if any(len(points.get(label, ())) < MIN_SAMPLES for label in LABELS):
            return reply | {
                "committed": False,
                "reason": "Collect repeated dry and moist references.",
            }
        dry, moist = (points[label] for label in LABELS)
        if not (max(dry) < min(moist) or max(moist) < min(dry)):
            if self.state.calibration(source) is not None:
                self.state.void_calibration(
                    source, "overlapping_references", suspended, points_after=cutoff
                )
            return reply | {
                "committed": False,
                "reason": "References overlap. Only raw readings are usable.",
            }
        cal, _ = self.state.commit_calibration(
            source,
            [(mean(dry), 0.0), (mean(moist), 1.0)],
            setup_points=len(points),
            records=suspended,
        )
        return reply | {"committed": True, "cal": cal}

    def calibration_suspensions(self, source: str, cal: str | None) -> list[Record]:
        """Suspend affected acting rules even when installing the first fit."""
        affected = self.state.calibration_dependents(source, cal) | {source}
        rules = {e.key: e.body for e in self.journal.entries(kinds=("rule",))}
        return [
            ("rule", key, rule | {"state": "suspended"})
            for key, rule in rules.items()
            # A rule still waiting at the console was reviewed on the old calibration too.
            if rule["state"] in ("armed", "paused", "proposed", "tested")
            and (
                (cal is not None and any(item.get("cal") == cal for item in rule["inputs"]))
                or (
                    "then" in rule["effect"]
                    and any(
                        item["ref"] in affected or item["producer"] in affected
                        for item in rule["inputs"]
                    )
                )
            )
        ]

    def _read(
        self,
        thing: str,
        link: Link,
        refs: list[str],
        boot: str,
        not_before: int,
        *,
        newer_than: int | None = None,
    ) -> tuple[Mapping[str, Any], SampleIdentity] | None:
        reply = self.drivers.call(thing, "read", {"refs": refs})
        if not isinstance(reply, Result) or errors(reply.result, "methods.schema.json", "samples"):
            return None
        sample: Mapping[str, Any] = reply.result
        names = [
            item["n"]
            for key in ("pack", "claims", "captures", "unknown")
            for item in sample.get(key, ())
        ]
        if (
            sorted(names) != sorted(refs)
            or sample["boot"] != boot
            or boot != link.session.boot
            or diff(sample["tick"], not_before) < 0
            or (newer_than is not None and diff(sample["tick"], newer_than) <= 0)
            or not self.state.seen_sample(thing, boot, sample["seq"])
        ):
            return None
        identity: SampleIdentity = {"boot": boot, "seq": sample["seq"], "tick": sample["tick"]}
        # Even a sample from a failed batch must not be accepted again after a restart.
        self.journal.append("setup_sample", identity, key=thing)
        return sample, identity

    def _record(self, kind: str, key: str, body: dict[str, object]) -> None:
        previous = self.journal.last(kind, key)
        if previous is None or previous.body != body:
            self.journal.append(kind, body, key=key)


def _visible_refs(link: Link, grant: Grant) -> list[str]:
    desc = link.description
    installation = desc["nm:site"]["installation"]
    return [
        ref
        for ref, prop in desc.get("properties", {}).items()
        if prop.get("nm:site", {}).get("subject", installation) in grant["subjects"]
    ]


def _domains(link: Link) -> set[str]:
    return {cap["nm:stop"] for cap in link.description.get("actions", {}).values()}


def _outputs_inhibited(health: Result, domains: set[str]) -> bool:
    return domains <= set(cast(list[str], health.result["latched"])) and not health.result["leases"]


def _stop_required() -> dict[str, object]:
    return {
        "refused": refusal(
            "inhibited",
            "after_owner",
            field="outputs_inhibited",
            bound="press the local stop for every output domain",
        )
    }


def _unavailable_health() -> dict[str, object]:
    return {
        "refused": refusal("unavailable", "later", field="health", retry_after_ms=READ_RETRY_MS)
    }


def _installation_digest(link: Link) -> str:
    return record_digest(
        {
            "description": link.description,
            "wiring": [asdict(connection) for connection in link.wiring],
        }
    )


def _finding(code: str, passed: bool, detail: str) -> dict[str, str]:
    return {"code": code, "severity": "ok" if passed else "fail", "detail": detail}


def _wiring(link: Link) -> list[dict[str, str]]:
    if not link.wiring:
        return [
            _finding("wiring_sheet", False, "Supply the installation wiring sheet at the console.")
        ]
    findings: list[dict[str, str]] = []
    pins: dict[str, str] = {}
    for connection in link.wiring:
        pin, signal = connection.pin, connection.signal
        if pin in pins:
            findings.append(
                _finding("pin_conflict", False, f"{pin} has both {pins[pin]} and {signal}.")
            )
        pins[pin] = signal
        if not 0 < connection.signal_mv <= connection.pin_max_mv:
            findings.append(
                _finding(
                    "voltage_domain", False, f"{signal} is outside the declared domain of {pin}."
                )
            )
    return findings or [_finding("wiring", True, "Declared pins and voltage domains passed.")]
