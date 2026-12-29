"""Principal-bound handles for masked captures, with bytes retained by the worker."""

import base64
import binascii
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from ..contract.canonical import digest
from ..contract.messages import Result
from .driver_host import DriverHost
from .records import Fact, Grant, refusal
from .times import Clock, ObservationClock, iso, parse_iso


@dataclass(frozen=True)
class Capture:
    """A capture bound to its device session and installed retention."""

    thing: str
    ref: str
    boot: str
    handle: str
    size: int
    digest: str
    media: str
    expires_ms: int
    frame_ms: int
    journal_rev: int


class EvidenceStore:
    """Keep node handles private and issue a separate handle for each principal."""

    def __init__(self, drivers: DriverHost, clock: Clock, observations: ObservationClock) -> None:
        self.drivers, self.clock = drivers, clock
        self.observations = observations
        self.samples: dict[str, Capture] = {}
        self.handles: dict[str, tuple[str, str]] = {}
        self.issued: dict[tuple[str, str], str] = {}

    def remember(
        self,
        fact: Fact,
        entry: Mapping[str, Any],
        boot: str,
        frame_ms: int,
        grants: Sequence[Grant],
    ) -> None:
        """Remember only captures matching the installed masked capture sheet."""
        thing, _, ref = fact["producer"].rpartition("/")
        link = self.drivers.links[thing]
        prop = link.description["properties"][ref]
        sheet = prop.get("nm:capture", {})
        camera = prop.get("nm:site", {}).get("camera", {})
        expires = min(
            self.drivers.sample_ms(thing, entry["expires"]),
            frame_ms + 1000 * min(sheet.get("ttl_s", 0), camera.get("retention_s", 0)),
        )
        if (
            not sheet.get("masked")
            or not camera.get("indicator")
            or entry["media"] != sheet["media"]
            or entry["bytes"] > sheet["max_bytes"]
            or not frame_ms <= self.clock() < expires
        ):
            return
        sample = fact.get("inputs", [""])[0]
        capture = Capture(
            thing,
            ref,
            boot,
            entry["handle"],
            entry["bytes"],
            entry["digest"],
            entry["media"],
            expires,
            frame_ms,
            fact["journal_rev"],
        )
        self.samples[sample] = capture
        for grant in grants:
            key = grant["principal"], sample
            if key not in self.issued and "revoked" not in grant and self.allowed(grant, capture):
                handle = f"evd:{uuid4().hex}"
                self.issued[key] = handle
                self.handles[handle] = key

    def _current(self, capture: Capture, now: int) -> bool:
        """Keep the same clock boundary for an issued handle as for its source fact."""
        return (
            self.observations.continuous(now, capture.journal_rev)
            and capture.frame_ms <= now < capture.expires_ms
        )

    def prune(self) -> None:
        """Drop expired node and principal handles."""
        now = self.clock()
        self.samples = {k: c for k, c in self.samples.items() if self._current(c, now)}
        self.handles = {h: pair for h, pair in self.handles.items() if pair[1] in self.samples}
        self.issued = {pair: h for h, pair in self.handles.items()}

    def view(self, grant: Grant, fact: Fact) -> Fact:
        """Attach an expiring handle to a capture visible to this principal."""
        sample = next(iter(fact.get("inputs", [])), "")
        capture = self.samples.get(sample)
        if capture is None or fact["state"] != "fresh" or not self.allowed(grant, capture):
            return fact
        key = grant["principal"], sample
        handle = self.issued.get(key)
        if handle is None:
            return fact
        view: Fact = fact.copy()
        view["value"] = dict(fact["value"]) | {"handle": handle}
        return view

    def allowed(self, grant: Grant | None, capture: Capture) -> bool:
        """Check subject, expiry, scope and camera limits against the current grant."""
        link = self.drivers.links.get(capture.thing)
        now = self.clock()
        if (
            not self._current(capture, now)
            or grant is None
            or link is None
            or link.lost
            or link.loss_pending
            or link.session.boot != capture.boot
            or (link.fresh_after_ms is not None and capture.frame_ms <= link.fresh_after_ms)
        ):
            return False
        prop = link.description["properties"][capture.ref]
        subject = prop.get("nm:site", {}).get(
            "subject", link.description["nm:site"]["installation"]
        )
        limits = grant["attention"]
        camera = limits.get("camera")
        detectors: list[dict[str, Any]] = [
            item["nm:detect"]
            for item in link.description["properties"].values()
            if "nm:detect" in item
        ]
        return (
            "revoked" not in grant
            and parse_iso(grant["expires"]) > now
            and "evidence" in grant["scopes"]
            and subject in grant["subjects"]
            and limits["evidence_policy_max"] == "crop"
            and f"{capture.thing}/{capture.ref}" in limits["inputs"]
            and capture.size <= limits.get("evidence_max_bytes", 0)
            and camera is not None
            and all(
                set(sheet["regions"]) <= set(camera["regions"])
                and set(sheet["classes"]) <= set(camera["classes"])
                for sheet in detectors
            )
            and now < capture.frame_ms + camera["retention_s"] * 1000
        )

    def fetch(self, principal: str, handle: str) -> tuple[Capture, str, bytes] | None:
        """Fetch indexed parts and verify the exact byte count and digest."""
        key = self.handles.get(handle)
        if key is None or key[0] != principal or key[1] not in self.samples:
            return None
        capture = self.samples[key[1]]
        if not self._current(capture, self.clock()):
            return None
        data = bytearray()
        parts = 1
        for part in range(max(1, capture.size)):
            reply = self.drivers.call(
                capture.thing, "read", {"handle": capture.handle, "part": part}
            )
            if not isinstance(reply, Result):
                return None
            body = reply.result
            if body.get("handle") != capture.handle or body.get("part") != part:
                return None
            if part == 0:
                count = body.get("of")
                if type(count) is not int or count < 1:
                    return None
                parts = count
            if body["of"] != parts or parts > max(1, capture.size):
                return None
            try:
                chunk = base64.b64decode(str(body.get("b64", "")), validate=True)
            except binascii.Error:
                return None
            data.extend(chunk)
            if len(data) > capture.size or (not chunk and capture.size):
                return None
            if part + 1 == parts:
                break
        raw = bytes(data)
        if len(raw) != capture.size or digest(raw) != capture.digest:
            return None
        return capture, key[1], raw

    def result(
        self, handle: str, rev: int, result: tuple[Capture, str, bytes], retention_s: int
    ) -> dict[str, object]:
        """Encode the verified evidence tool result."""
        capture, sample, raw = result
        return {
            "handle": handle,
            "journal_rev": rev,
            "media": capture.media,
            "bytes": capture.size,
            "digest": capture.digest,
            "b64": base64.b64encode(raw).decode(),
            "expires": iso(min(capture.expires_ms, capture.frame_ms + retention_s * 1000)),
            "origin": {
                "thing": capture.thing,
                "ref": capture.ref,
                "sample": sample,
                "masked": True,
            },
        }

    def refused(self, handle: str, rev: int, reason: str) -> dict[str, object]:
        """Return the same result shape for denied, expired or unverifiable evidence."""
        return {
            "handle": handle,
            "journal_rev": rev,
            "refused": refusal(reason, "never", field="handle"),
        }
