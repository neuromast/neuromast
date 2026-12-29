"""The living world state: facts per subject, projected from the journal, and their builders."""

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from ..contract.canonical import Json, canonical_json, digest
from .inventory import LINK_LOST, capture_detail
from .journal import Entry, Journal, Record
from .records import Fact, Input, LastValid, Objective
from .times import HOUR_MS, Clock, ObservationClock, iso, parse_iso

BUILDERS = ("last@1", "calibrate@1", "window@1")
"""The builders this gateway runs. `debounce`, `duration_in_state` and `count_table` are refused."""


class BuilderError(ValueError):
    """An objective names a builder or source this gateway cannot build."""


class WorldState:
    """Facts keyed `subject/fact`, each committed by one journal entry of kind `fact`."""

    def __init__(self, journal: Journal, clock: Clock) -> None:
        self.journal = journal
        self.clock = clock
        self.observations = ObservationClock()
        self._facts: dict[str, Fact] = {}
        self._seq: dict[str, tuple[str, int]] = {}
        if journal.quarantined:
            return
        for entry in journal.entries(kinds=("fact", "setup_sample")):
            if entry.kind == "setup_sample":
                self._restore_sequence(str(entry.key), entry.body["boot"], entry.body["seq"])
            else:
                fact = self._remember(entry)
                producer = fact["producer"]
                thing, _, _ = producer.partition("/")
                inputs = fact.get("inputs", ())
                if thing.startswith("urn:nm:thing:") and len(inputs) == 1:
                    source, _, position = inputs[0].partition("#")
                    boot, dot, seq = position.rpartition(".")
                    if source == producer and boot and dot and seq.isdecimal():
                        self._restore_sequence(thing, boot, int(seq))

    def ingest(
        self,
        thing: Mapping[str, Any],
        sample: Mapping[str, Any],
        observed_ms: int,
        sim: bool,
        frame_time: Callable[[int], int] | None = None,
        *,
        after_ms: int | None = None,
        after_handshake_read: bool = False,
    ) -> list[Fact]:
        """Turn one `read` result or `report` into raw facts, journalling any gap in `seq`."""
        thing_id: str = thing["id"]
        boot, seq = str(sample["boot"]), int(sample["seq"])
        before_reconnect = after_ms is not None and (
            observed_ms < after_ms or (observed_ms == after_ms and not after_handshake_read)
        )
        if before_reconnect or not self.seen_sample(thing_id, boot, seq):
            return []
        made: list[Fact] = []
        for record in sample.get("pack", ()):
            value = next(record[k] for k in ("v", "vb", "vs") if k in record)
            # A number the journal's canonical JSON cannot write is a faulty reading, not a value.
            why = None if _writable(value) else "fault"
            value = value if why is None else None
            made.append(self._raw(thing, record["n"], value, why, boot, seq, observed_ms, sim))
        for claim in sample.get("claims", ()):
            ref = claim["n"]
            prop = thing["properties"][ref]
            sheet = prop.get("nm:detect", {})
            items = claim["items"]
            valid = (
                claim["model"] == sheet.get("model")
                and sorted(item["region"] for item in items) == sorted(sheet.get("regions", ()))
                and all(
                    (item["cov"] < sheet["min_cov"] and "why" in item and "cls" not in item)
                    or (item["cov"] >= sheet["min_cov"] and item.get("cls") in sheet["classes"])
                    for item in items
                )
            )
            frame = frame_time(claim["frame"]) if frame_time is not None else observed_ms
            if after_ms is not None and frame <= after_ms:
                continue
            value = {"model": claim["model"], "items": items} if valid else None
            made.append(
                self._raw(thing, ref, value, None if valid else "fault", boot, seq, frame, sim)
            )
        for capture in sample.get("captures", ()):
            frame = frame_time(capture["frame"]) if frame_time is not None else observed_ms
            if after_ms is not None and frame <= after_ms:
                continue
            metadata = {name: capture[name] for name in ("bytes", "digest", "media")}
            made.append(self._raw(thing, capture["n"], metadata, None, boot, seq, frame, sim))
        for missing in sample.get("unknown", ()):
            made.append(
                self._raw(thing, missing["n"], None, missing["why"], boot, seq, observed_ms, sim)
            )
        return made

    def seen_sample(self, thing: str, boot: str, seq: int) -> bool:
        """Accept a newer sample, including those read solely for commissioning."""
        last = self._seq.get(thing)
        if last is not None and last[0] == boot:
            if seq <= last[1]:
                return False
            if seq > last[1] + 1:
                self.journal.append(
                    "gap", {"thing": thing, "boot": boot, "after": last[1], "seq": seq}
                )
        self._seq[thing] = (boot, seq)
        return True

    def _restore_sequence(self, thing: str, boot: str, seq: int) -> None:
        last = self._seq.get(thing)
        if last is None or last[0] != boot or seq > last[1]:
            self._seq[thing] = (boot, seq)

    def model_sample(self, raw: Fact, name: str, producer: str, value: bool) -> None:
        """Publish one simulated inference with the exact artifact digest as producer."""
        fact: Fact = {
            "subject": raw["subject"],
            "fact": name,
            "kind": "inferred",
            "state": "fresh",
            "value": value,
            "observed": raw["observed"],
            "produced": iso(self.clock()),
            "producer": producer,
            "inputs": [*raw.get("inputs", []), producer],
            "simulated": True,
            "journal_rev": 0,
        }
        if "valid_until" in raw:
            fact["valid_until"] = raw["valid_until"]
        current = self._facts.get(f"{raw['subject']}/{name}")
        if current is None or _content(current) != _content(fact):
            self._commit(fact)

    def blind_models(
        self, source: str, subject: str, name: str, producers: set[str], *, why: str
    ) -> set[tuple[str, str]]:
        """Invalidate a simulated model fact and the current builders derived from it."""
        raw = self.latest(source)
        if not producers:
            return set()
        key = f"{subject}/{name}"
        affected = {(key, producer) for producer in producers}
        dependencies = {key}
        selected: dict[str, Fact] = {}
        while True:
            count = len(selected)
            for ref, fact in self._facts.items():
                if ref in selected:
                    continue
                inputs = set(fact.get("inputs", ()))
                if (ref == key and fact["producer"] in producers) or (
                    ref != key
                    and (
                        bool(inputs & dependencies)
                        or (bool(inputs & producers) and source in _sources(fact))
                    )
                ):
                    selected[ref] = fact
                    dependencies.add(ref)
            if count == len(selected):
                break
        if key not in self._facts:
            # Give the first failed version a visible blind state, even before it publishes.
            producer = min(producers)
            selected[key] = Fact(
                subject=subject,
                fact=name,
                kind="inferred",
                state="unknown",
                value=None,
                observed=raw["observed"] if raw else iso(self.clock()),
                produced=iso(self.clock()),
                producer=producer,
                simulated=True,
                inputs=[*(raw.get("inputs", []) if raw else [source]), producer],
                journal_rev=0,
            )
        pending: list[Record] = []
        for ref, fact in selected.items():
            affected.add((ref, fact["producer"]))
            if fact["state"] != "blind" or fact.get("why") not in (
                "model_health",
                "model_replaced",
            ):
                blind = _unknown(fact, why, fact)
                blind["state"] = "blind"
                blind["produced"] = iso(self.clock())
                pending.append(("fact", ref, _fact_body(blind)))
        if pending:
            for entry in self.journal.append_many(pending):
                self._remember(entry)
        return affected

    def latest(self, key: str) -> Fact | None:
        """The current fact for `subject/fact`, or for a device ref, with its age applied."""
        if key.startswith("urn:nm:thing:"):
            key = next((k for k, f in self._facts.items() if f["producer"] == key), key)
        fact = self._facts.get(key)
        return None if fact is None else self._aged(fact)

    def link_unavailable(
        self, thing: Mapping[str, Any], simulated: bool, *, known_only: bool = False
    ) -> None:
        """Invalidate the link's inputs and their dependants without inventing a sample."""
        at = iso(self.clock())
        site = thing["nm:site"]
        sources: set[str] = set()
        pending: list[Record] = []
        for ref, prop in thing["properties"].items():
            subject = prop.get("nm:site", {}).get("subject", site["installation"])
            key = f"{subject}/{ref}"
            producer = f"{thing['id']}/{ref}"
            previous = self._facts.get(key)
            sources.add(producer)
            if (previous is None and known_only) or (
                previous is not None and previous["producer"] != producer
            ):
                continue
            sources.add(key)
            fact: Fact = previous or {
                "subject": subject,
                "fact": ref,
                "kind": "inferred"
                if prop.get("nm:type") in ("capture", "detect")
                else prop["nm:kind"],
                "state": "unknown",
                "value": None,
                "observed": at,
                "produced": at,
                "producer": producer,
                "inputs": [],
                "attest": site["attest"],
                "journal_rev": 0,
            }
            if previous is None and "unit" in prop:
                fact["unit"] = prop["unit"]
            if previous is None and simulated:
                fact["simulated"] = True
            if (missing := _lost_fact(cast(Fact, fact | {"inputs": []}), at)) is not None:
                pending.append(("fact", key, _fact_body(missing)))
        # Window builders name their input by subject/fact. Raw and other derived facts
        # carry device refs in their lineage. Walk both forms until all dependants are found.
        while True:
            dependants = [
                (key, fact)
                for key, fact in self._facts.items()
                if key not in sources and _sources(fact) & sources
            ]
            if not dependants:
                break
            for key, fact in dependants:
                sources.add(key)
                if (missing := _lost_fact(fact, at)) is not None:
                    pending.append(("fact", key, _fact_body(missing)))
        if pending:
            for entry in self.journal.append_many(pending):
                self._remember(entry)

    def snapshot(self, upto: int | None = None, subject: str | None = None) -> list[Fact]:
        """Every fact as committed at revision `upto` (the head by default)."""
        if upto is None:
            facts = list(self._facts.values())
        else:
            kept: dict[str, Fact] = {}
            for entry in self.journal.entries(upto=upto, kinds=("fact",)):
                kept[cast(str, entry.key)] = cast(Fact, entry.body | {"journal_rev": entry.rev})
            facts = list(kept.values())
        return [self._aged(f) for f in facts if subject is None or f["subject"] == subject]

    def changes(self, after: int, upto: int, subject: str | None = None) -> list[Fact]:
        """The latest version of each fact committed strictly after `after`, up to `upto`."""
        kept: dict[str, Fact] = {}
        for entry in self.journal.entries(after, upto, kinds=("fact",)):
            kept[cast(str, entry.key)] = cast(Fact, entry.body | {"journal_rev": entry.rev})
        return [self._aged(f) for f in kept.values() if subject is None or f["subject"] == subject]

    def history(
        self, key: str, since_ms: int, until_ms: int, limit: int, *, producer: str | None = None
    ) -> list[dict[str, Any]]:
        """Points of one fact observed in `[since_ms, until_ms]`, oldest first."""
        points: list[dict[str, Any]] = []
        for entry in self.journal.entries(kinds=("fact",), key=key):
            observed = parse_iso(entry.body["observed"])
            if since_ms <= observed <= until_ms and (
                producer is None or entry.body["producer"] == producer
            ):
                point = {"observed": entry.body["observed"], "value": entry.body["value"]}
                points.append(point | {"state": entry.body["state"]})
        return points[-limit:]

    def calibrate(self, ref: str, points: Sequence[tuple[float, float]]) -> str:
        """Record a calibration of a raw ref as `(raw, index)` points, and return its id."""
        cal, _ = self.commit_calibration(ref, points)
        return cal

    def commit_calibration(
        self,
        ref: str,
        points: Sequence[tuple[float, float]],
        *,
        setup_points: int | None = None,
        records: Sequence[Record] = (),
    ) -> tuple[str, list[str]]:
        """Install a fit and invalidate its previous dependent facts atomically."""
        raws = [raw for raw, _ in points]
        if len(points) != 2 or raws[0] == raws[1]:
            raise BuilderError("two references with separate raw readings are needed")
        body: dict[str, object] = {"ref": ref, "points": [list(p) for p in points]}
        n = self.journal.count("calibration") + 1
        cal = f"cal:{n}#{digest(canonical_json(cast(Json, body)))[7:11]}"
        if setup_points is not None:
            body["setup_points"] = setup_points
        return cal, self._change_calibration(ref, body | {"cal": cal}, records)

    def void_calibration(
        self, ref: str, reason: str, records: Sequence[Record], *, points_after: int | None = None
    ) -> list[str]:
        """Record the removal of a calibration, keeping raw readings and fact history."""
        body: dict[str, object] = {"ref": ref, "cal": None, "reason": reason}
        if points_after is not None:
            body["points_after"] = points_after
        return self._change_calibration(ref, body, records)

    def calibration_dependents(self, ref: str, cal: str | None) -> set[str]:
        """Fact refs whose recorded lineage depends on this calibration or raw ref."""
        affected: set[str] = set()
        frontier = {ref}
        while frontier:
            new = {
                key
                for key, fact in self._facts.items()
                if key not in affected
                and fact["producer"] != ref
                and ((cal is not None and fact.get("cal") == cal) or _sources(fact) & frontier)
            }
            affected.update(new)
            frontier = new
        return affected

    def _change_calibration(
        self, ref: str, body: Mapping[str, object], records: Sequence[Record]
    ) -> list[str]:
        pending: list[Record] = [("calibration", ref, body), *records]
        old_cal = self.calibration(ref)
        affected: set[str] = (
            self.calibration_dependents(ref, old_cal) if old_cal is not None else set()
        )
        if old_cal is not None:
            now = iso(self.clock())
            for key in sorted(affected):
                fact = self._facts[key]
                void = _unknown(fact, "calibration_void", fact)
                void["observed"] = void["produced"] = now
                void.pop("cal", None)
                pending.append(("fact", key, _fact_body(void)))
            raw = self.latest(ref)
            if raw is not None and raw.get("cal") == old_cal:
                raw = raw.copy()
                raw.pop("cal")
                pending.append(("fact", f"{raw['subject']}/{raw['fact']}", _fact_body(raw)))
        for entry in self.journal.append_many(pending):
            if entry.kind == "fact":
                self._remember(entry)
        return sorted(affected)

    def calibration(self, ref: str) -> str | None:
        """The current calibration id of a raw ref."""
        entry = self.journal.last("calibration", ref)
        return None if entry is None else cast(str | None, entry.body["cal"])

    def pin_calibration(self, item: Input) -> Input | None:
        """Bind an acting input to its current fit. Never substitute for a supplied pin.

        A recalibration removes the old pin from affected facts before the next sample.
        Follow their recorded sources through windows to the current raw calibration,
        even in that interval. A void fit or conflicting sources cannot be approved.
        """
        fact = self.latest(item["ref"])
        if fact is not None and fact["producer"] != item["producer"]:
            fact = None
        sources: set[str] = _sources(fact) if fact is not None else set()
        if item["producer"].startswith("urn:nm:thing:"):
            sources.add(item["producer"])
        seen: set[str] = set()
        cal: str | None = None
        while sources:
            source = sources.pop()
            seen.add(source)
            if source in self._facts:
                sources.update(_sources(self._facts[source]) - seen)
            elif (entry := self.journal.last("calibration", source)) is not None:
                current = entry.body["cal"]
                if current is None or (cal is not None and current != cal):
                    return None
                cal = current
        if cal is None and fact is not None:
            if fact.get("why") in ("calibration_void", "uncalibrated"):
                return None
            cal = fact.get("cal")  # A calibration supplied by the installation.
        if "cal" in item and item["cal"] != cal:
            return None
        bound = item.copy()
        if cal is not None:
            bound["cal"] = cal
        return bound

    def calibration_changed(self, ref: str, expected: str) -> bool:
        """Whether a known raw or derived input has moved off its pinned calibration."""
        entry = self.journal.last("calibration", ref)
        if entry is not None:
            return entry.body["cal"] != expected
        fact = self.latest(ref)
        return fact is not None and (
            fact.get("cal", expected) != expected or fact.get("why") == "calibration_void"
        )

    def build(self, objective: Objective) -> list[Fact]:
        """Run an objective's builders in order over its sources and earlier maintained facts."""
        subject = objective["subjects"][0]
        made: list[Fact] = []
        previous: str | None = None
        for item in objective["maintain"]:
            params = item.get("params", {})
            builder = item["builder"]
            if builder == "window@1":
                of = params.get("of", previous)
                if of is None:
                    raise BuilderError("window@1 needs a fact to follow")
                fact = self._window(subject, item["fact"], f"{subject}/{of}", params)
            else:
                source = self.latest(params.get("of", objective["sources"][0]))
                if source is None:
                    previous = item["fact"]
                    continue
                fact = self._derive(subject, item["fact"], builder, source)
            previous = item["fact"]
            current = self._facts.get(f"{subject}/{item['fact']}")
            if current is None or _content(current) != _content(fact):
                made.append(self._commit(fact))
        return made

    def _raw(
        self,
        thing: Mapping[str, Any],
        ref: str,
        value: Any,
        why: str | None,
        boot: str,
        seq: int,
        observed_ms: int,
        sim: bool,
    ) -> Fact:
        prop: dict[str, Any] = thing["properties"][ref]
        site: dict[str, Any] = prop.get("nm:site", {})
        producer = f"{thing['id']}/{ref}"
        age_s = prop.get("nm:fresh", {}).get(
            "max_age_s", prop.get("nm:capture", {}).get("ttl_s", 0)
        )
        fact: Fact = {
            "subject": site.get("subject", thing["nm:site"]["installation"]),
            "fact": ref,
            "value": value,
            "kind": "inferred" if prop.get("nm:type") in ("detect", "capture") else prop["nm:kind"],
            "state": "fresh",
            "observed": iso(observed_ms),
            "produced": iso(self.clock()),
            "valid_until": iso(observed_ms + round(age_s * 1000)),
            "producer": producer,
            "inputs": [f"{producer}#{boot}.{seq}"],
            "attest": thing["nm:site"]["attest"],
            "journal_rev": 0,
        }
        if "unit" in prop:
            fact["unit"] = prop["unit"]
        calibration = self.journal.last("calibration", producer)
        cal = site.get("cal", "none") if calibration is None else calibration.body["cal"]
        if cal not in (None, "none"):
            fact["cal"] = cal
        if isinstance(value, str) and value not in prop.get("enum", ()):
            fact["world_text"] = True
        if sim:
            fact["simulated"] = True
        if why is not None:
            fact = _unknown(fact, why, self._facts.get(f"{fact['subject']}/{ref}"))
            if prop.get("nm:type") == "capture" and (detail := capture_detail(why)):
                fact["detail"] = detail
        return self._commit(fact)

    def _derive(self, subject: str, name: str, builder: str, source: Fact) -> Fact:
        fact: Fact = {
            "subject": subject,
            "fact": name,
            "value": source["value"],
            "kind": source["kind"] if builder == "last@1" else "computed",
            "state": source["state"],
            "observed": source["observed"],
            "produced": iso(self.clock()),
            "producer": f"builder:{builder}{_model_suffix(source)}",
            "inputs": source.get("inputs", []),
            "journal_rev": 0,
        }
        kept = ("valid_until", "attest", "simulated", "world_text", "cal")
        carried = {name: value for name, value in source.items() if name in kept}
        fact = cast(Fact, fact | carried)
        if source.get("detail") == LINK_LOST:
            lost = _unknown(fact, "no_response", self._facts.get(f"{subject}/{name}"))
            lost["detail"] = LINK_LOST
            return lost
        if builder == "calibrate@1":
            fact["unit"] = "/"
            cal = self.calibration(source["producer"])
            if cal is None or source.get("cal") != cal:
                previous = self._facts.get(f"{subject}/{name}")
                invalidated = previous is not None and previous.get("why") == "calibration_void"
                reason = "calibration_void" if invalidated else "uncalibrated"
                fact.pop("cal", None)
                return _unknown(fact, reason, previous)
            fact["cal"] = cal
            if source["value"] is not None:
                fact["value"] = round(self._index(source["producer"], source["value"]), 4)
        elif builder != "last@1":
            raise BuilderError(f"unsupported builder: {builder}")
        elif "unit" in source:
            fact["unit"] = source["unit"]
        if source["state"] in ("unknown", "blind"):
            fact = _unknown(
                fact, source.get("why", source["state"]), self._facts.get(f"{subject}/{name}")
            )
            if "detail" in source:
                fact["detail"] = source["detail"]
        if source["state"] == "blind":
            fact["state"] = "blind"
        return fact

    def _window(self, subject: str, name: str, of: str, params: Mapping[str, Any]) -> Fact:
        """Least-squares slope of `of` per hour over the last `span_s` seconds."""
        now = self.clock()
        source = self.latest(of)
        cal = source.get("cal") if source else None
        model_suffix = _model_suffix(source)
        producer = source["producer"] if model_suffix and source is not None else None
        start = now - int(params["span_s"]) * 1000
        points = [
            (parse_iso(e.body["observed"]), float(e.body["value"]))
            for e in self.journal.entries(kinds=("fact",), key=of)
            if e.body["state"] == "fresh"
            and isinstance(e.body["value"], int | float)
            and e.body.get("cal") == cal
            and (producer is None or e.body["producer"] == producer)
            and start <= parse_iso(e.body["observed"]) <= now
        ][-10_000:]
        fact: Fact = {
            "subject": subject,
            "fact": name,
            "value": None,
            "kind": "computed",
            "state": "unknown",
            "observed": iso(points[-1][0] if points else now),
            "produced": iso(now),
            "producer": f"builder:window@1{model_suffix}",
            "inputs": [of],
            "journal_rev": 0,
        }
        if source is not None and source.get("simulated"):
            fact["simulated"] = True
        if cal is not None:
            fact["cal"] = cal
        if source is not None and source["state"] in ("unknown", "blind"):
            fact["observed"] = source["observed"]
            missing = _unknown(
                fact, source.get("why", source["state"]), self.latest(f"{subject}/{name}")
            )
            missing["state"] = source["state"]
            if source.get("detail") == LINK_LOST:
                missing["detail"] = LINK_LOST
            return missing
        times = {t for t, _ in points}
        if len(times) < 2:
            fact["why"] = "too_few_points"
            return fact
        mean_t = sum(t for t, _ in points) / len(points)
        mean_v = sum(v for _, v in points) / len(points)
        top = sum((t - mean_t) * (v - mean_v) for t, v in points)
        bottom = sum((t - mean_t) ** 2 for t, _ in points)
        fact["value"] = round(top / bottom * HOUR_MS, 6)
        fact["state"] = "stale" if source and source["state"] == "stale" else "fresh"
        if source is not None and "valid_until" in source:
            # As last@1 and calibrate@1 do: the trend ages out with its source.
            fact["valid_until"] = source["valid_until"]
        return fact

    def _index(self, ref: str, raw: float) -> float:
        entry = self.journal.last("calibration", ref)
        assert entry is not None
        (r0, i0), (r1, i1) = entry.body["points"]
        return i0 + (raw - r0) * (i1 - i0) / (r1 - r0)

    def _commit(self, fact: Fact) -> Fact:
        key = f"{fact['subject']}/{fact['fact']}"
        return self._remember(self.journal.append("fact", _fact_body(fact), key=key))

    def _remember(self, entry: Entry) -> Fact:
        committed = cast(Fact, entry.body | {"journal_rev": entry.rev})
        self.observations.committed(entry.at, entry.rev)
        self._facts[cast(str, entry.key)] = committed
        return committed

    def _aged(self, fact: Fact) -> Fact:
        now = self.clock()
        continuous = self.observations.continuous(now, fact["journal_rev"])
        if fact.get("detail") == LINK_LOST and (last := fact.get("last_valid")) is not None:
            elapsed = now - parse_iso(last["observed"])
            if continuous and elapsed >= 0:
                return cast(Fact, fact | {"last_valid": last | {"age_ms": elapsed}})
            # A future timestamp gives no defensible age, even zero.
            return fact
        if fact["state"] == "fresh":
            observed = parse_iso(fact["observed"])
            future = observed > now or observed > parse_iso(fact["produced"])
            expired = "valid_until" in fact and now >= parse_iso(fact["valid_until"])
            if not continuous or future or expired:
                return cast(Fact, fact | {"state": "stale"})
        return fact


def _unknown(fact: Fact, why: str, previous: Fact | None) -> Fact:
    """The same fact with no value, keeping the last fresh value of `previous` in `last_valid`."""
    made = cast(
        Fact, {k: v for k, v in fact.items() if k not in ("valid_until", "last_valid", "detail")}
    )
    made["value"] = None
    made["state"] = "unknown"
    made["why"] = why
    if previous is not None and previous["value"] is not None:
        made["last_valid"] = LastValid(value=previous["value"], observed=previous["observed"])
    elif previous is not None and "last_valid" in previous:
        last = previous["last_valid"]
        made["last_valid"] = LastValid(value=last["value"], observed=last["observed"])
    return made


def _writable(value: object) -> bool:
    """Whether canonical JSON can write `value`: no infinity, NaN or int beyond a double."""
    if not isinstance(value, int | float):
        return True
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _lost_fact(fact: Fact, at: str) -> Fact | None:
    if fact.get("detail") == LINK_LOST:
        return None
    missing = _unknown(fact, "no_response", fact)
    missing["detail"] = LINK_LOST
    missing["observed"] = missing["produced"] = at
    return missing


def _sources(fact: Fact) -> set[str]:
    return {ref.split("#")[0] for ref in fact.get("inputs", [])}


def _fact_body(fact: Fact) -> dict[str, object]:
    return {k: v for k, v in fact.items() if k != "journal_rev"}


def _model_suffix(fact: Fact | None) -> str:
    if fact is None:
        return ""
    producer = fact["producer"].split("#")[-1]
    return f"#{producer}" if producer.startswith("model:sha256:") else ""


def _content(fact: Fact) -> tuple[object, ...]:
    return (
        fact["producer"],
        fact["value"],
        fact["state"],
        fact.get("cal"),
        fact.get("why"),
        fact.get("detail"),
        fact["observed"],
    )
