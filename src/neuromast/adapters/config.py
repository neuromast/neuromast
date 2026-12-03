"""Load the launcher's description, credentials and qualification evidence."""

import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from neuromast.data import ROOT, VECTORS

Obj = dict[str, Any]
FIXTURES = VECTORS / "fixtures"
DELEGATED_CONFIG = "adapter.config.json"
DELEGATED_STATE = "state"


def _unique(pairs: list[tuple[str, Any]]) -> Obj:
    result: Obj = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON member")
        result[name] = value
    return result


def decode(raw: bytes) -> Obj:
    def invalid(token: str) -> None:
        raise ValueError("non-finite JSON number")

    def number(token: str) -> int | float:
        n = float(token)
        if not math.isfinite(n):
            raise ValueError("non-finite JSON number")
        if n.is_integer() and abs(n) <= 2**53 - 1:
            return int(n)
        return n

    value = json.loads(
        raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=invalid, parse_float=number
    )
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return cast(Obj, value)


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class Validator(Protocol):
    def is_valid(self, instance: object) -> bool: ...


@cache
def input_validator(schema: bytes) -> Validator:
    return cast(
        Validator,
        import_module("jsonschema").Draft202012Validator(decode(schema), registry=Registry[Any]()),
    )


@cache
def validator(name: str, fragment: str = "") -> Validator:
    registry: Registry[Any] = Registry()
    for path in (ROOT / "schemas").glob("*.schema.json"):
        schema = decode(path.read_bytes())
        resource = Resource(contents=schema, specification=DRAFT202012)
        registry = registry.with_resource(schema["$id"], resource)
    ref = f"https://neuromast.example/schemas/v0.5/{name}.schema.json{fragment}"
    cls = import_module("jsonschema").Draft202012Validator
    return cast(Validator, cls({"$ref": ref}, registry=registry))


def checked(name: str, obj: Obj) -> Obj:
    if not validator(name).is_valid(obj):
        raise ValueError(f"invalid {name}")
    return obj


def canonical(value: Any) -> bytes:
    """Encode qualification records in RFC 8785 order and number spelling."""
    if isinstance(value, dict):
        members = cast(Obj, value)
        keys = sorted(members, key=lambda s: s.encode("utf-16-be"))
        return b"{" + b",".join(encode(k) + b":" + canonical(members[k]) for k in keys) + b"}"
    if isinstance(value, list):
        return b"[" + b",".join(map(canonical, cast(list[Any], value))) + b"]"
    if type(value) is int and abs(value) > 2**53 - 1:
        raise ValueError("integer exceeds interoperable JSON range")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        if not value:
            return b"0"
        number = Decimal(repr(value)).normalize()
        if -6 <= number.adjusted() < 21:
            return format(number, "f").encode()
        return format(number, "e").encode()
    return encode(value)


@dataclass
class Config:
    thing: str
    launched_by: str
    values: Obj
    ops: dict[str, list[str]]
    secrets: dict[str, bytes] = field(repr=False)

    @classmethod
    def load(cls, path: Path, types: dict[str, str], *, output: bool) -> "Config":
        data = checked("driver-config", decode(path.read_bytes()))
        expected = "authority" if output else "driver_host"
        values: Obj = data["config"].copy()
        if data["launched_by"] != expected or values.keys() != types.keys():
            raise ValueError("launcher or configuration keys do not match driver")
        fds: dict[str, int] = {}
        for key, kind in types.items():
            value = values[key]
            if kind == "secret":
                if not isinstance(value, dict):
                    raise ValueError("secret requires an inherited descriptor")
                fd = int(values.pop(key)["secret_fd"])
                if fd in fds.values():
                    raise ValueError("secret descriptor reused")
                fds[key] = fd
            elif type(value) is not {"string": str, "integer": int, "boolean": bool}[kind]:
                raise ValueError(f"wrong type for {key}")
        secrets: dict[str, bytes] = {}
        for key, fd in fds.items():
            with os.fdopen(fd, "rb") as stream:
                secrets[key] = stream.read()
        return cls(data["thing"], expected, values, data.get("ops", {}), secrets)


@dataclass
class Installation:
    config: Config
    installed: Obj
    manifest: bytes
    records: dict[str, Obj]
    simulated: bool = False

    def __post_init__(self) -> None:
        checked("installed-description", self.installed)
        maker = checked("manifest", decode(self.manifest))
        if "fw" not in self.site:
            raise ValueError("installed description requires firmware identity")
        if (
            self.config.thing != self.installed["id"]
            or digest(self.manifest) != self.site["manifest"]
            or maker["version"]["model"] != self.model
            or self.site["binding"] != "stdio/nm05"
        ):
            raise ValueError("installation does not match manifest or launcher")
        for group in ("properties", "actions"):
            entries: Obj = self.installed.get(group, {})
            originals: Obj = maker.get(group, {})
            if entries.keys() != originals.keys() or any(
                any(entries[ref].get(k) != v for k, v in cap.items())
                for ref, cap in originals.items()
            ):
                raise ValueError("installation changed maker capabilities")
        if self.config.launched_by != ("authority" if self.actions else "driver_host"):
            raise ValueError("incorrect launcher for installed outputs")

    @property
    def actions(self) -> Obj:
        return self.installed.get("actions", {})

    @property
    def site(self) -> Obj:
        return self.installed["nm:site"]

    @property
    def model(self) -> str:
        return self.installed["version"]["model"]

    def qualification(self, ref: str, op: str, interface: str) -> Obj | None:
        if op not in self.config.ops.get(ref, []):
            return None
        action = self.actions.get(ref, {})
        site = action.get("nm:site", {})
        key = site.get("qual", {}).get(op)
        rec = self.records.get(key)
        if not rec or not validator("qualification").is_valid(rec):
            return None
        payload = {k: v for k, v in rec.items() if k != "id"}
        if key != rec["id"] or key != "qual:" + hashlib.sha256(canonical(payload)).hexdigest()[:16]:
            return None
        direction = site.get("direction", {}).get(op)
        if action.get("nm:type") == "pulse" and op == action.get("nm:safe") == "off":
            # The installed direction map for a pulse only has a slot for the write.
            direction = "towards"
        if (
            any(
                rec[k] != v
                for k, v in {
                    "model": self.model,
                    "fw": self.site["fw"],
                    "interface": interface,
                    "ref": ref,
                    "op": op,
                    "admit": action.get("nm:admit"),
                    "class": site.get("class"),
                    "direction": direction,
                }.items()
            )
            or (rec["mode"] == "simulated") != self.simulated
        ):
            return None
        if rec["apply_ms"] > action["nm:limits"].get("apply_ms", 0):
            return None
        return rec


def read_only(config: Config, maker: Obj, fw: str, sites: Obj | None = None) -> Installation:
    """Describe the installed read-only process when there is no commissioned output."""
    manifest = encode(maker)
    thing = config.thing
    properties = {
        ref: {
            **cap,
            "forms": [{"href": ref, "op": ["readproperty"]}],
            "nm:site": {"subject": maker["title"], **(sites or {}).get(ref, {})},
        }
        for ref, cap in maker["properties"].items()
    }
    installed = {
        "@context": [
            "https://www.w3.org/2022/wot/td/v1.1",
            "https://neuromast.example/ns/v0.5/context.jsonld",
        ],
        "title": maker["title"],
        "id": thing,
        "version": {**maker["version"], "instance": "1"},
        "properties": properties,
        "actions": {},
        "base": f"nm+stdio://{thing[-16:]}/",
        "securityDefinitions": {"local": {"scheme": "nosec"}},
        "security": ["local"],
        "nm:site": {
            "installation": thing[-16:],
            "binding": "stdio/nm05",
            "sec": "os",
            "attest": "none",
            "manifest": digest(manifest),
            "fw": fw,
        },
    }
    return Installation(config, installed, manifest, {})
