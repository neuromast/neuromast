"""The contract library against the key, serial and tag vectors, and at its own edges."""

import json
from typing import Any

import pytest

from neuromast.contract import tags
from neuromast.contract.args import (
    ArgsError,
    ArgValue,
    canonical_args,
    check_args,
    is_name,
    is_token,
)
from neuromast.contract.authority import Challenge
from neuromast.contract.canonical import canonical_json, wire_json
from neuromast.contract.frame import FrameError, encode_frame, frame_tag, parse_frame
from neuromast.contract.keys import hkdf, session_keys
from neuromast.contract.messages import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    Error,
    MessageError,
    Notification,
    Refusal,
    Request,
    Result,
    decode,
    encode,
    refused,
)
from neuromast.contract.ticks import diff, wrap

from .support import AUTHORITY, KEYS, LINK, SERIAL, THING, jsonl


def frame_keys() -> dict[str, bytes | None]:
    keys: dict[str, bytes | None] = {"none": None, "link": LINK}
    for s in KEYS["session_keys"]["sessions"]:
        pair = session_keys(LINK, s["ng"], s["nd"])
        assert (pair.g2d.hex(), pair.d2g.hex()) == (s["g2d"], s["d2g"])
        keys[f"g2d#{s['session']}"] = pair.g2d
        keys[f"d2g#{s['session']}"] = pair.d2g
    return keys


FRAME_KEYS = frame_keys()


def test_key_schedule() -> None:
    assert LINK.hex() == KEYS["link_key"]["hex"]
    assert AUTHORITY.hex() == KEYS["auth_key"]["hex"]
    assert KEYS["instance_id"]["thing"] == THING
    assert len(FRAME_KEYS) == 12


def test_hkdf_rfc_5869_case_1() -> None:
    okm = hkdf(bytes([0x0B] * 22), bytes(range(13)), bytes(range(0xF0, 0xFA)), 42)
    assert okm.hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    )


@pytest.mark.parametrize("row", SERIAL, ids=lambda row: str(row["n"]))
def test_frame(row: dict[str, Any]) -> None:
    line: bytes = row["line"].encode()
    key = FRAME_KEYS[row["key"]]
    frame = parse_frame(line)
    assert (frame.counter, frame.tag, frame.body) == (
        row["counter"],
        row["tag"],
        row["json"].encode(),
    )
    if key is None:
        assert encode_frame(None, 7, frame.body) == line
    elif row.get("why") == "bad_tag":
        assert not frame.verifies(key)
    else:
        assert frame.verifies(key)
        assert encode_frame(key, frame.counter, frame.body) == line


@pytest.mark.parametrize(
    "line",
    [
        b"1\t-",
        b"01\t" + b"0" * 32 + b"\t{}",
        b"x\t-\t{}",
        b"1\t-\t{}",
        b"1\tabc\t{}",
        b"1\t" + b"G" * 32 + b"\t{}",
    ],
)
def test_not_a_frame(line: bytes) -> None:
    with pytest.raises(FrameError):
        parse_frame(line)


def test_a_frame_holds_no_raw_tab() -> None:
    with pytest.raises(FrameError):
        encode_frame(LINK, 1, b'{"a":"\t"}')
    assert frame_tag(LINK, 0, b"{}") != frame_tag(LINK, 1, b"{}")


@pytest.mark.parametrize("row", SERIAL, ids=lambda row: str(row["n"]))
def test_message_round_trip(row: dict[str, Any]) -> None:
    body: bytes = row["json"].encode()
    assert encode(decode(body)) == body


def parse_canonical(text: str) -> dict[str, ArgValue]:
    args: dict[str, ArgValue] = {}
    for member in filter(None, text.split("&")):
        name, value = member.split("=")
        kind, literal = value[0], value[2:]
        args[name] = literal if kind == "s" else int(literal) if kind == "i" else literal == "1"
    return args


@pytest.mark.parametrize(
    "vector", jsonl("tags-nm05.jsonl"), ids=lambda v: f"{v['kind']}-{v['cmd']}"
)
def test_authority_tag(vector: dict[str, Any]) -> None:
    f: list[str] = vector["preimage"].split("\n")[1:]
    if vector["kind"] == "pair":
        tag = tags.pair_proof(LINK, f[0], f[1], f[2], f[3])
    elif vector["kind"] == "chal":
        tag = tags.challenge_proof(
            AUTHORITY, f[0], f[1], f[2], f[3], int(f[4]), int(f[5]), int(f[6]), f[7], f[8]
        )
    elif vector["kind"] == "auth":
        args = parse_canonical(f[7])
        assert canonical_args(args) == f[7]
        tag = tags.auth_tag(AUTHORITY, f[0], f[1], f[2], int(f[3]), f[4], f[5], int(f[6]), args)
    elif vector["kind"] == "renew":
        tag = tags.renew_tag(AUTHORITY, f[0], f[1], f[2], int(f[3]), f[4], f[5], int(f[6]))
    else:
        tag = tags.refusal_proof(
            AUTHORITY, f[0], f[1], f[2], int(f[3]), f[4], f[5], int(f[6]), f[7]
        )
    assert tag == vector["tag"]


def test_tags_on_the_wire() -> None:
    """Every proof and every accepted tag in the serial vectors recomputes from typed values."""
    asked: dict[Any, tuple[Request, str]] = {}
    counts = {"chal": 0, "auth": 0, "renew": 0, "refuse": 0}
    for row in SERIAL:
        message = decode(row["json"].encode())
        if isinstance(message, Request):
            asked[message.id] = (message, row["boot"])
            continue
        if isinstance(message, Notification) or message.id not in asked:
            continue
        request, boot = asked[message.id]
        p: Any = request.params
        if isinstance(message, Error):
            refusal = message.refusal
            assert refusal is not None
            data: Any = refusal.data
            live = request.method == "write" and "adm" in p
            assert ("proof" in refusal.data) == (live and refusal.reason != "command_conflict")
            if "proof" in refusal.data:
                counts["refuse"] += 1
                assert refusal.data["proof"] == tags.refusal_proof(
                    AUTHORITY,
                    THING,
                    boot,
                    p["adm"]["nonce"],
                    p["adm"]["end"],
                    p["cmd"],
                    p["ref"],
                    data["rev"],
                    refusal.reason,
                )
            continue
        r: Any = message.result
        if request.method == "challenge":
            counts["chal"] += 1
            challenge = Challenge(
                p["an"],
                r["nonce"],
                r["boot"],
                r["rev"],
                r["now"],
                r["end"],
                p["ref"],
                p["cmd"],
                r["proof"],
            )
            assert challenge.verifies(AUTHORITY, THING)
            assert challenge.admission().nonce == r["nonce"]
        elif request.method == "write" and "adm" in p and "dup" not in r:
            counts["auth"] += 1
            assert p["auth"] == tags.auth_tag(
                AUTHORITY,
                THING,
                boot,
                p["adm"]["nonce"],
                p["adm"]["end"],
                p["cmd"],
                p["ref"],
                p["rev"],
                check_args(p["args"]),
            )
        elif request.method == "renew":
            counts["renew"] += 1
            assert p["auth"] == tags.renew_tag(
                AUTHORITY,
                THING,
                boot,
                p["adm"]["nonce"],
                p["adm"]["end"],
                p["cmd"],
                p["ref"],
                p["rev"],
            )
    assert counts == {"chal": 32, "auth": 16, "renew": 2, "refuse": 10}


def test_canonical_args() -> None:
    assert canonical_args({}) == ""
    args: dict[str, ArgValue] = {"msg": "water_me", "for_ms": 5000, "on": True, "a": 1, "b": "1"}
    assert canonical_args(args) == "a=i:1&b=s:1&for_ms=i:5000&msg=s:water_me&on=b:1"
    assert canonical_args({"on": False, "n": -5}) == "n=i:-5&on=b:0"
    assert check_args(args) == args


@pytest.mark.parametrize(
    "args",
    [
        [],
        {str(i): 0 for i in range(9)},
        {"Bad": 1},
        {"a" * 25: 1},
        {"": 1},
        {1: 1},
        {"a": 1.5},
        {"a": 1 << 31},
        {"a": "two words"},
        {"a": "x" * 49},
        {"a": None},
    ],
)
def test_bad_args(args: object) -> None:
    with pytest.raises(ArgsError):
        check_args(args)


def test_names_and_tokens() -> None:
    assert is_name("level_pct") and is_name("a" * 24) and not is_name("9a") and not is_name("a-b")
    assert is_token("A.b:c-9_") and is_token("x" * 48) and not is_token("") and not is_token(5)
    assert check_args({"a": -(1 << 31), "b": (1 << 31) - 1}) == {
        "a": -(1 << 31),
        "b": (1 << 31) - 1,
    }


def test_ticks() -> None:
    assert wrap((1 << 32) + 104) == 104
    assert diff(104, 4294967000) == 400
    assert diff(4294967000, 104) == -400


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (1e21, "1e+21"),
        (1e-7, "1e-7"),
        (0.000001, "0.000001"),
        (333333333.33333329, "333333333.3333333"),
        (1e30, "1e+30"),
        (4.50, "4.5"),
        (2e-3, "0.002"),
        (1e-27, "1e-27"),
        (-0.0, "0"),
        (5e-324, "5e-324"),
        (-1.7976931348623157e308, "-1.7976931348623157e+308"),
        (100.0, "100"),
        (1 << 68, "295147905179352830000"),
        (-12, "-12"),
        (0.97, "0.97"),
        (1.5e-9, "1.5e-9"),
    ],
)
def test_canonical_number(value: float, text: str) -> None:
    assert canonical_json(value) == text.encode()


def test_canonical_json() -> None:
    names = {
        "€": "Euro Sign",
        "\r": "Carriage Return",
        "דּ": "Hebrew Letter Dalet With Dagesh",
        "1": "One",
        "\U0001f600": "Emoji: Grinning Face",
        "\u0080": "Control",
        "ö": "Latin Small Letter O With Diaeresis",
    }
    order = [json.loads(b"[" + canonical_json(k) + b"]")[0] for k in names]
    assert list(json.loads(canonical_json(names))) == sorted(
        order, key=lambda k: k.encode("utf-16-be")
    )
    assert list(json.loads(canonical_json(names)))[:2] == ["\r", "1"]
    assert list(json.loads(canonical_json(names)))[-2:] == ["\U0001f600", "דּ"]
    assert canonical_json({"b": [1, None, True, "€\n"], "a": {}}) == (
        '{"a":{},"b":[1,null,true,"€\\n"]}'.encode()
    )
    assert wire_json({"b": "€", "a": 1}) == '{"b":"\\u20ac","a":1}'
    with pytest.raises(ValueError, match="NaN"):
        canonical_json(float("nan"))


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"{", PARSE_ERROR),
        (b'{"jsonrpc":"2.0","id":NaN,"result":{}}', PARSE_ERROR),
        (b'{"jsonrpc":"2.0","id":1,"id":1,"result":{}}', INVALID_PARAMS),
        (b"[]", INVALID_REQUEST),
        (b'{"jsonrpc":"1.0","id":1,"result":{}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":true,"result":{}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"result":[]}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"method":"fly","params":{}}', METHOD_NOT_FOUND),
        (b'{"jsonrpc":"2.0","method":"write","params":{}}', METHOD_NOT_FOUND),
        (b'{"jsonrpc":"2.0","id":1,"method":"read","params":[]}', INVALID_PARAMS),
        (b'{"jsonrpc":"2.0","id":1,"error":"no"}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"error":{"code":"1","message":"m"}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"m","data":[]}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"m","more":1}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1.5,"error":{"code":1,"message":"m"}}', INVALID_REQUEST),
    ],
)
def test_not_a_message(body: bytes, code: int) -> None:
    with pytest.raises(MessageError) as caught:
        decode(body)
    assert caught.value.code == code


def test_messages() -> None:
    parse_error = Error(None, PARSE_ERROR, "parse error")
    assert parse_error.refusal is None
    assert decode(encode(parse_error)) == parse_error
    refusal = Refusal(
        {"reason": "busy", "enforcer": "device", "retry": "later", "retry_after_ms": 5}
    )
    error = refused(3, refusal)
    assert error.refusal == refusal
    assert (refusal.reason, refusal.enforcer, refusal.retry) == ("busy", "device", "later")
    for message in (
        error,
        Request("a", "health", {}),
        Result(1, {"cmd": "c"}),
        Notification("event", {"kind": "fault", "tick": 1, "fault": "x"}),
    ):
        assert decode(encode(message)) == message


@pytest.mark.parametrize(
    "data",
    [
        {"reason": "tired", "enforcer": "device", "retry": "never"},
        {"reason": "busy", "enforcer": "device", "retry": "soon"},
        {"reason": "busy", "retry": "never"},
        {"reason": "out_of_range", "enforcer": "device", "retry": "never", "field": "for_ms"},
    ],
)
def test_not_a_refusal(data: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="refusal"):
        Refusal(data)
