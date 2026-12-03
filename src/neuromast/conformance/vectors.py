"""Replay the v0.5 golden vectors against the contract and simulated devices."""

import json
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict, cast

from neuromast.adapters import simulators
from neuromast.adapters.instrument import Journal
from neuromast.contract import tags
from neuromast.contract.args import ArgValue, canonical_args
from neuromast.contract.authority import (
    Admission,
    Challenge,
    admission_deadline,
    may_readmit,
    replaced_unused,
)
from neuromast.contract.canonical import digest
from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.keys import authority_key, link_key, session_keys, thing_id
from neuromast.data import VECTORS
from neuromast.sim.plant import FW, MANIFEST
from neuromast.sim.port import Clock, Memory, SimPort

from .report import Report, Verdict
from .schema import valid

DEFAULT_VECTORS = VECTORS
SERIAL_GROUPS = {
    "pair": "P",
    "session": "A",
    "drops": "A",
    "write": "W",
    "crash": "W",
    "recovery": "W",
    "unknown": "R",
    "hold": "L",
    "replace": "L",
    "preview": "W",
    "boundary": "W",
    "wrap": "L",
    "level": "L",
    "interlock": "L",
    "evict": "W",
    "handover": "A",
    "stop": "S",
    "reboot": "S",
    "wipe": "P",
}


class WireRow(TypedDict):
    n: int
    dir: str
    expect: str
    line: str | None
    json: str | None
    schema: str | None


class SerialRow(WireRow):
    group: str
    at: int
    key: str
    counter: int
    tag: str
    why: NotRequired[str]


class StdioRow(WireRow):
    fixture: str


class VectorInputError(ValueError):
    """A vector file that is malformed, or holds other than its expected number of cases."""


# The number of cases in each packaged vector file; a test keeps these equal to the files.
CASES = {"serial-nm05": 243, "stdio-instrument": 95, "tags-nm05": 75, "authority-nm05": 13}
_TEXT = (str, type(None))
_WIRE: dict[str, tuple[type, ...]] = {
    "n": (int,),
    "dir": (str,),
    "expect": (str,),
    "line": _TEXT,
    "json": _TEXT,
    "schema": _TEXT,
}
FIELDS: dict[str, dict[str, tuple[type, ...]]] = {
    "serial-nm05": {
        **_WIRE,
        "group": (str,),
        "at": (int,),
        "key": (str,),
        "counter": (int,),
        "tag": (str,),
    },
    "stdio-instrument": {**_WIRE, "fixture": (str,)},
    "tags-nm05": {"kind": (str,), "preimage": (str,), "tag": (str,)},
    "authority-nm05": {"rule": (str,), "given": (dict,), "expect": (str, int)},
}


class ReplayDiverged(RuntimeError):
    """The node asked for a random value the vectors do not script: it left the vector path."""


def _script(bodies: list[object]) -> Callable[[int], bytes]:
    """The node's random values, in the order the vectors record them."""
    results = [cast(dict[str, object], body) for body in bodies if isinstance(body, dict)]
    values = {
        size: iter([bytes.fromhex(str(r[name])) for r in results if isinstance(r.get(name), str)])
        for size, name in [(16, "nd"), (8, "nonce")]
    }

    def rand(size: int) -> bytes:
        value = next(values.get(size, iter(())), None)
        if value is None:
            raise ReplayDiverged(
                f"the node asked for more {size}-byte random values than the vectors script"
            )
        return value

    return rand


def _jsonl(root: Path, name: str) -> list[dict[str, object]]:
    """Load one vector file, checking each row's field types and the number of cases."""
    path = root / f"{name}.jsonl"
    rows: list[dict[str, object]] = []
    for number, text in enumerate(path.read_bytes().splitlines(), 1):
        try:
            row = json.loads(text)
        except ValueError:
            raise VectorInputError(f"{path.name} line {number} is not JSON") from None
        if not isinstance(row, dict):
            raise VectorInputError(f"{path.name} line {number} is not a JSON object")
        row = cast(dict[str, object], row)
        for field, types in FIELDS[name].items():
            if type(row.get(field, ...)) not in types:
                kinds = " or ".join("null" if t is type(None) else t.__name__ for t in types)
                raise VectorInputError(f"{path.name} line {number}: {field!r} must be {kinds}")
        body = row.get("json")
        try:
            if isinstance(body, str) and not isinstance(json.loads(body), dict):
                raise ValueError
        except ValueError:
            raise VectorInputError(
                f"{path.name} line {number}: 'json' must hold an object"
            ) from None
        rows.append(row)
    if len(rows) != CASES[name]:
        raise VectorInputError(f"{path.name} holds {len(rows)} cases, not {CASES[name]}")
    return rows


def _wire_valid(row: WireRow, envelope: str) -> bool:
    if row["json"] is None:
        return row["expect"] == "no_reply"
    message = json.loads(row["json"])
    if not valid(message, envelope):
        return False
    match row["schema"]:
        case "refusal":
            return valid(message["error"]["data"], "refusal.schema.json")
        case str(definition):
            return valid(
                message.get("params", message.get("result")), "methods.schema.json", definition
            )
        case None:
            return False


def _serial_row_valid(row: SerialRow, raw: bytes, keys: dict[str, bytes | None]) -> bool:
    frame = parse_frame(raw)
    key = keys[row["key"]]
    if frame.body.decode() != row["json"] or (frame.counter, frame.tag) != (
        row["counter"],
        row["tag"],
    ):
        return False
    if row.get("why") == "bad_tag":
        return key is not None and not frame.verifies(key)
    return encode_frame(key, frame.counter, frame.body) == raw


def _serial(root: Path, report: Report, keys: dict[str, bytes | None]) -> None:
    rows = cast(list[SerialRow], _jsonl(root, "serial-nm05"))
    bodies = [json.loads(row["json"] or "{}").get("result") for row in rows]
    store = Memory()
    store.save({"boot": 6})
    clock = Clock(92000)
    port = SimPort(clock, store, _script(bodies))
    port.node.seq = 26
    port.node.open_window()
    pending: list[bytes] = []
    counts: dict[str, int] = defaultdict(int)
    failures: dict[str, list[int]] = defaultdict(list)
    position = 0
    try:
        for position, row in enumerate(rows, 1):
            n, group = row["n"], row["group"]
            if n != position or group not in SERIAL_GROUPS or row["dir"] not in (">", "<"):
                raise ValueError(f"invalid serial vector metadata at line {position}")
            if n == 74:
                clock.ms = 140101
                if b'"cmd":"c18","state":"completed"' not in port.read():
                    failures[group].append(n)
            if n == 79:
                port.plant.soil = None
            if n == 136:
                port.plant.soil = 24650
            if n in (169, 183, 196, 203):
                port.plant.cover = "open" if n in (169, 196) else "closed"
            if n in (223, 235, 241):
                port.reboot()
            if n == 235 and (not pending or b'"cmd":"c24","state":"running"' not in pending.pop()):
                failures[group].append(n)
            if n == 241:
                port.node.wipe()

            clock.ms = row["at"]
            line = (row["line"] or "").encode()
            counts[group] += 1
            good = _wire_valid(row, "message.schema.json") and _serial_row_valid(row, line, keys)
            if row["schema"] == "refusal":
                counts["refusals"] += 1
            if row["dir"] == ">":
                if pending:
                    good = False
                port.write(line)
                pending = port.read().splitlines(keepends=True)
                good = good and (row["expect"] != "drop" or not pending)
            else:
                if n in (78, 102):
                    pending.extend(port.node.report(["soil_raw"]))
                elif n in (222, 231):
                    pending.extend(port.node.local_stop("glow" if n == 222 else "lamp", n == 222))
                else:
                    pending.extend(port.read().splitlines(keepends=True))
                good = good and bool(pending) and pending[0] == line
                if pending:
                    pending.pop(0)
            if not good:
                failures[group].append(n)
                if row["schema"] == "refusal":
                    failures["refusals"].append(n)
    except ReplayDiverged as error:
        _diverged(rows, position, str(error), counts, failures, report)
        return
    if pending:
        failures[rows[-1]["group"]].append(rows[-1]["n"])
    for group, category in {**SERIAL_GROUPS, "refusals": "W"}.items():
        bad = failures[group]
        report.add(
            f"serial/{group}",
            category,
            "fail" if bad or not counts[group] else "pass",
            f"Vector lines differing from fixture: {bad}."
            if bad
            else f"{counts[group]} vector lines.",
            "simulated",
        )


def _diverged(
    rows: list[SerialRow],
    stopped: int,
    cause: str,
    counts: dict[str, int],
    failures: dict[str, list[int]],
    report: Report,
) -> None:
    """Report a replay the node left: its group fails, and groups with lines left are skipped."""
    group = rows[stopped - 1]["group"]
    left = {row["group"] for row in rows[stopped:]}
    left.update("refusals" for row in rows[stopped - 1 :] if row["schema"] == "refusal")
    for name, category in {**SERIAL_GROUPS, "refusals": "W"}.items():
        bad = failures[name]
        verdict: Verdict = "fail"
        if name == group:
            detail = f"The node diverged from the vectors at line {stopped}: {cause}."
        elif bad:
            detail = f"Vector lines differing from fixture: {bad}."
        elif name in left or not counts[name]:
            verdict, detail = "skip", f"Not replayed: the node diverged at line {stopped}."
        else:
            verdict, detail = "pass", f"{counts[name]} vector lines."
        report.add(f"serial/{name}", category, verdict, detail, "simulated")


def _stdio(root: Path, report: Report) -> None:
    rows = cast(list[StdioRow], _jsonl(root, "stdio-instrument"))
    names = (simulators.PRINTER, simulators.SPECTRO, simulators.TRAY)
    if any(row["fixture"] not in names or row["n"] != n for n, row in enumerate(rows, 1)):
        raise ValueError("invalid stdio vector metadata")
    refusal_count = 0
    bad_refusals: list[int] = []
    with TemporaryDirectory() as directory:
        for fixture in names:
            group = "C" if fixture == simulators.TRAY else "I"
            selected = [row for row in rows if row["fixture"] == fixture]
            if not (simulators.FIXTURES / f"{fixture}.driver.json").is_file():
                report.add(
                    f"stdio/{fixture}",
                    group,
                    "skip",
                    "Adapter simulator needs the design fixtures in its source checkout.",
                    "simulated",
                )
                continue
            install = simulators.installation(fixture)
            journal = Journal(Path(directory) / f"{fixture}.db")
            try:
                node = (
                    simulators.SimTray(install)
                    if fixture == simulators.TRAY
                    else simulators.SimInstrument(install, journal)
                )
                pending: list[bytes] = []
                bad: list[int] = []
                for row in selected:
                    line = (row["line"] or "").encode()
                    good = _wire_valid(row, "message-stdio.schema.json")
                    match row["dir"]:
                        case ">":
                            good = good and not pending
                            pending = node.exchange(line)
                        case "<":
                            reply = pending.pop(0) if pending else b""
                            good = good and reply == line
                        case "!":
                            good = good and not pending
                        case _:
                            good = False
                    if not good:
                        bad.append(row["n"])
                    if row["schema"] == "refusal":
                        refusal_count += 1
                        if not good:
                            bad_refusals.append(row["n"])
                if pending:
                    bad.append(selected[-1]["n"])
            finally:
                journal.db.close()
            report.add(
                f"stdio/{fixture}",
                group,
                "fail" if bad or not selected else "pass",
                f"Vector lines differing from fixture: {bad}."
                if bad
                else f"{len(selected)} vector lines.",
                "simulated",
            )
    report.add(
        "stdio/refusals",
        "I",
        "fail" if bad_refusals else "pass" if refusal_count else "skip",
        f"Refusals differing from fixture: {bad_refusals}."
        if bad_refusals
        else f"{refusal_count} vector refusals exercised.",
        "simulated",
    )


def _tag(kind: str, fields: list[str], authority: bytes, link: bytes) -> str:
    match kind, fields:
        case "pair", [thing, model, fw, manifest]:
            return tags.pair_proof(link, thing, model, fw, manifest)
        case "chal", [thing, boot, an, nonce, rev, now, end, ref, cmd]:
            return tags.challenge_proof(
                authority, thing, boot, an, nonce, int(rev), int(now), int(end), ref, cmd
            )
        case (("auth" | "renew" | "refuse"), [thing, boot, nonce, end, cmd, ref, rev, *extra]):
            if kind == "renew" and not extra:
                return tags.renew_tag(authority, thing, boot, nonce, int(end), cmd, ref, int(rev))
            (tail,) = extra
            if kind == "refuse":
                return tags.refusal_proof(
                    authority, thing, boot, nonce, int(end), cmd, ref, int(rev), tail
                )
            args: dict[str, ArgValue] = {}
            for member in filter(None, tail.split("&")):
                name, _, value = member.partition("=")
                token = value[2:]
                args[name] = (
                    int(token) if value[0] == "i" else (token == "1") if value[0] == "b" else token
                )
            if canonical_args(args) == tail:
                return tags.auth_tag(
                    authority, thing, boot, nonce, int(end), cmd, ref, int(rev), args
                )
        case _:
            pass
    raise ValueError("invalid authority-tag vector")


class AdmissionFields(TypedDict):
    boot: str
    nonce: str
    end: int
    cmd: str
    ref: str
    rev: int


class ChallengeFields(AdmissionFields):
    an: str
    now: int
    proof: str


def _authority(case: dict[str, object], auth: bytes, thing: str) -> str | int:
    given = cast(dict[str, object], case["given"])
    match case["rule"]:
        case "DC-26":
            admission = Admission(**cast(AdmissionFields, given["admission"]))
            refusal = cast(dict[str, object], given["refusal"])
            return "readmit" if may_readmit(auth, thing, admission, refusal) else "uncertain"
        case "DC-24":
            earlier = Admission(**cast(AdmissionFields, given["earlier"]))
            newer = Challenge(**cast(ChallengeFields, given["newer"]))
            return "dead_now" if replaced_unused(auth, thing, earlier, newer) else "wait_until_end"
        case "DC-30":
            deadline = admission_deadline(**cast(dict[str, int], given))
            return "refuse" if deadline is None else deadline
        case _:
            raise ValueError("unknown authority vector rule")


def _fixtures(root: Path, report: Report) -> None:
    schemas = {
        ".manifest.json": "manifest.schema.json",
        ".installed.json": "installed-description.schema.json",
        ".driver.json": "driver.schema.json",
        ".config.json": "driver-config.schema.json",
    }
    index = json.loads((root / "records" / "INDEX.json").read_bytes())["records"]
    entries = [
        (path, schema)
        for suffix, schema in schemas.items()
        for path in sorted(root.glob("*" + suffix))
    ]
    entries.extend((root / "records" / name, schema) for name, schema in sorted(index.items()))
    records = root / "records"
    if set(index) != {p.name for p in records.glob("*.json") if p.name != "INDEX.json"}:
        report.add("fixture/index", "X", "fail", "The record index differs from the fixture files.")
    for path, schema in entries:
        ok = valid(json.loads(path.read_bytes()), schema)
        report.add(
            f"fixture/{path.name}",
            "X" if path.parent.name == "records" else "D",
            "pass" if ok else "fail",
            f"Schema {schema}.",
            "simulated",
        )


def replay(root: Path, report: Report) -> None:
    """Run vector files and fixtures without opening an external device or route."""
    key_data = json.loads((root / "keys-nm05.json").read_bytes())
    try:
        secret = bytes.fromhex(key_data["secret_S"])
        link, auth, thing = link_key(secret), authority_key(secret), thing_id(secret)
        keys: dict[str, bytes | None] = {"none": None, "link": link}
        ok = (link.hex(), auth.hex(), thing) == (
            key_data["link_key"]["hex"],
            key_data["auth_key"]["hex"],
            key_data["instance_id"]["thing"],
        )
        for session in key_data["session_keys"]["sessions"]:
            pair = session_keys(link, session["ng"], session["nd"])
            keys.update(
                {f"g2d#{session['session']}": pair.g2d, f"d2g#{session['session']}": pair.d2g}
            )
            ok = (pair.g2d.hex(), pair.d2g.hex()) == (session["g2d"], session["d2g"]) and ok
        ok = (
            ok
            and digest(MANIFEST) == key_data["fixtures"]["manifest"]
            and key_data["fixtures"]["fw"] == FW
        )
    except (TypeError, KeyError, ValueError) as error:
        raise VectorInputError(f"keys-nm05.json is malformed ({type(error).__name__})") from None
    report.add(
        "keys", "A", "pass" if ok else "fail", "Derived keys and fixture digests.", "simulated"
    )

    for name in ("tags-nm05", "authority-nm05"):
        for n, case in enumerate(_jsonl(root, name), 1):
            try:
                if name == "tags-nm05":
                    preimage = cast(str, case["preimage"]).split("\n")
                    kind = cast(str, case["kind"])
                    ok = preimage[0] == "nm05 " + kind and (
                        _tag(kind, preimage[1:], auth, link) == case["tag"]
                    )
                else:
                    ok = _authority(case, auth, thing) == case["expect"]
            except (TypeError, KeyError, ValueError, IndexError) as error:
                message = f"{name}.jsonl line {n} is malformed ({type(error).__name__})"
                raise VectorInputError(message) from None
            report.add(
                f"{name}/{n}", "K", "pass" if ok else "fail", f"Vector line {n}.", "simulated"
            )

    _serial(root, report, keys)
    _stdio(root, report)
    _fixtures(root / "fixtures", report)
