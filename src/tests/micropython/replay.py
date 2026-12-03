"""Replay the scripted plant exchange with the reference core on MicroPython Unix."""

import hashlib
import json
import sys
from binascii import hexlify, unhexlify

SRC = (__file__.rpartition("/")[0] or ".") + "/../.."
VECTORS = SRC + "/neuromast/data/vectors"
sys.path.insert(0, SRC)

from neuromast.node.core import Node  # noqa: E402


class Clock:
    def __init__(self):
        self.ms = 0

    def __call__(self):
        return self.ms


class Memory:
    def __init__(self):
        self.save({"boot": 6})

    def load(self):
        return json.loads(self.kept)

    def save(self, kept):
        self.kept = json.dumps(kept)


class Plant:
    def __init__(self):
        self.soil = 24718
        self.cover = "closed"
        self.outputs = {}

    def read(self, name):
        if name == "soil_raw" and self.soil is None:
            return None, "open_circuit"
        return {"soil_raw": self.soil, "button": False, "cover": self.cover}[name], None

    def drive(self, ref, args):
        self.outputs[ref] = args


class Dice:
    def __init__(self, rows):
        self.values = {16: [], 8: []}
        for row in rows:
            if row["dir"] == "<":
                result = json.loads(row["json"]).get("result", {})
                for size, field in ((16, "nd"), (8, "nonce")):
                    if field in result:
                        self.values[size].append(unhexlify(result[field]))

    def __call__(self, size):
        return self.values[size].pop(0)


def wire_keys():
    with open(VECTORS + "/keys-nm05.json") as fixture:
        keys = json.load(fixture)
    result = {"none": None, "link": unhexlify(keys["link_key"]["hex"])}
    for session in keys["session_keys"]["sessions"]:
        result["d2g#" + str(session["session"])] = unhexlify(session["d2g"])
    return result


def frame_body(line, counter, key):
    """Check the wire counter and authenticate the exact bytes from the node."""
    if not line.endswith(b"\n") or line.count(b"\n") != 1 or line.count(b"\t") != 2:
        raise ValueError("invalid frame: " + repr(line))
    head, tag, body = line[:-1].split(b"\t")
    if head != str(counter).encode():
        raise ValueError(f"expected counter {counter}, got {head!r}")
    expected = b"-"
    if key is None:
        if counter != 0:
            raise ValueError("untagged frame with nonzero counter")
    else:
        padded = key + bytes(64 - len(key))
        inner = hashlib.sha256(bytes(b ^ 0x36 for b in padded) + head + b"\n" + body)
        outer = hashlib.sha256(bytes(b ^ 0x5C for b in padded) + inner.digest())
        expected = hexlify(outer.digest()[:16])
    if tag != expected:
        raise ValueError(f"expected tag {expected!r}, got {tag!r}")
    return json.loads(body)


def same_json(actual, expected):
    """Ignore object member order, and compare arrays in sequence."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return len(actual) == len(expected) and all(
            key in actual and same_json(actual[key], expected[key]) for key in expected
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            same_json(actual[index], value) for index, value in enumerate(expected)
        )
    return actual == expected


class Replay:
    def __init__(self, rows):
        with open(SRC + "/neuromast/sim/nm-sim-plant.manifest.json", "rb") as fixture:
            self.manifest = fixture.read()
        firmware = b"nm-sim-plant firmware 1.0.0\n"
        self.fw = "sha256:" + hexlify(hashlib.sha256(firmware).digest()).decode()
        self.clock = Clock()
        self.storage = Memory()
        self.plant = Plant()
        self.dice = Dice(rows)
        self.keys = wire_keys()
        self.reboot()
        self.node.seq = 26
        self.clock.ms = 92000
        self.node.open_window()

    def reboot(self):
        self.clock.ms = 0
        self.node = Node(self.manifest, self.fw, self.plant, self.clock, self.storage, self.dice)
        self.sent = []

    def check_lost(self, counter, key, field, cmd, state):
        # These two frames never reach the gateway, so they have no output vector.
        if len(self.sent) != 1:
            raise ValueError(f"expected one lost frame, got {self.sent!r}")
        body = frame_body(self.sent.pop(), counter, self.keys[key])
        if (body[field]["cmd"], body[field]["state"]) != (cmd, state):
            raise ValueError(f"unexpected lost frame {body!r}")

    def drive(self, row):
        # Use the same world changes and their timing as tests/test_serial_vectors.py.
        n = row["n"]
        if n == 74:
            self.clock.ms = 140101
            self.sent += self.node.poll()
            self.check_lost(32, "d2g#1", "params", "c18", "completed")
        elif n == 79:
            self.plant.soil = None
        elif n == 136:
            self.plant.soil = 24650
        elif n in (169, 196):
            self.plant.cover = "open"
        elif n in (183, 203):
            self.plant.cover = "closed"
        elif n == 223:
            self.reboot()
        elif n == 235:
            self.check_lost(6, "d2g#4", "result", "c24", "running")
            self.reboot()
        elif n == 241:
            self.reboot()
            self.node.wipe()

        self.clock.ms = row["at"]
        if row["dir"] == ">":
            if self.sent:
                raise ValueError(f"unexpected pending output {self.sent!r}")
            self.sent = self.node.feed(row["line"].encode()) + self.node.poll()
            if self.sent and row["expect"] == "drop":
                raise ValueError(f"dropped input produced output {self.sent!r}")
            if not self.sent and row["expect"] != "drop":
                raise ValueError("accepted input produced no output")
            return None

        if n in (78, 102):
            self.sent += self.node.report(["soil_raw"])
        elif n == 222:
            self.sent += self.node.local_stop("glow", True)
        elif n == 231:
            self.sent += self.node.local_stop("lamp", False)
        else:
            self.sent += self.node.poll()
        if not self.sent:
            raise ValueError("missing output")
        return self.sent.pop(0)


def main():
    with open(VECTORS + "/serial-nm05.jsonl") as fixture:
        rows = [json.loads(line) for line in fixture]
    outputs = sum(row["dir"] == "<" for row in rows)
    replayed = verified = semantic = identical = 0
    try:
        replay = Replay(rows)
        for row in rows:
            try:
                line = replay.drive(row)
            except Exception:
                print(f"row {row['n']}: replay failed", file=sys.stderr)
                raise
            replayed += 1
            if line is None:
                continue
            identical += line == row["line"].encode()
            try:
                actual = frame_body(line, row["counter"], replay.keys[row["key"]])
            except ValueError as exc:
                print(f"row {row['n']}: {exc}", file=sys.stderr)
                continue
            verified += 1
            expected = json.loads(row["json"])
            if same_json(actual, expected):
                semantic += 1
            else:
                print(
                    f"row {row['n']}: expected JSON {expected!r}, got {actual!r}", file=sys.stderr
                )
        if replay.sent:
            raise ValueError(f"unexpected final output {replay.sent!r}")
    finally:
        print(
            f"MicroPython replay: {replayed}/{len(rows)} vector lines, "
            f"{verified}/{outputs} outputs verified, {semantic}/{outputs} semantic matches, "
            f"{identical}/{outputs} byte-identical"
        )
    return int(semantic != outputs)


if __name__ == "__main__":
    sys.exit(main())
