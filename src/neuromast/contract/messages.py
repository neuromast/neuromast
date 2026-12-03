"""JSON-RPC 2.0 messages without batches, and the refusal carried by error -32000."""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias, TypeVar, cast, get_args

from .canonical import Json, wire_json

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
REFUSED = -32000

Method: TypeAlias = Literal[
    "describe", "read", "write", "stop", "health", "hello", "pair", "challenge", "renew"
]
Notice: TypeAlias = Literal["report", "event"]
Reason: TypeAlias = Literal[
    "unsupported",
    "unpaired",
    "auth_failed",
    "denied",
    "out_of_range",
    "bad_unit",
    "over_budget",
    "stop_latched",
    "expired",
    "stale_revision",
    "command_conflict",
    "prereq",
    "interlock",
    "busy",
    "fenced",
    "inhibited",
    "unavailable",
    "fault",
]
Retry: TypeAlias = Literal[
    "never", "later", "new_admission", "after_local_reset", "after_reconcile", "after_owner"
]

METHODS: tuple[Method, ...] = get_args(Method)
NOTICES: tuple[Notice, ...] = get_args(Notice)
REASONS: tuple[Reason, ...] = get_args(Reason)
RETRIES: tuple[Retry, ...] = get_args(Retry)
BOUND_REASONS: tuple[Reason, ...] = ("out_of_range", "over_budget")


class MessageError(ValueError):
    """Bytes that are not one of this contract's messages; `code` is the JSON-RPC error code."""

    def __init__(self, code: int, text: str) -> None:
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class Refusal:
    """The `data` of a refused request, kept as sent so it passes on unchanged (DC-13)."""

    data: Mapping[str, Json]

    def __post_init__(self) -> None:
        if self.data.get("reason") not in REASONS or self.data.get("retry") not in RETRIES:
            raise ValueError("a refusal carries a known reason and retry")
        if not isinstance(self.data.get("enforcer"), str):
            raise ValueError("a refusal names its enforcer")
        if self.reason in BOUND_REASONS and not {"field", "value", "bound"} <= self.data.keys():
            raise ValueError("a refusal for a bound carries field, value and bound")

    @property
    def reason(self) -> Reason:
        """Why the request was refused."""
        return cast(Reason, self.data["reason"])

    @property
    def enforcer(self) -> str:
        """Who refused."""
        return cast(str, self.data["enforcer"])

    @property
    def retry(self) -> Retry:
        """When a retry can succeed."""
        return cast(Retry, self.data["retry"])


@dataclass(frozen=True)
class Request:
    """A request: `id` matches its reply."""

    id: int | str
    method: Method
    params: Mapping[str, Json]


@dataclass(frozen=True)
class Notification:
    """A `report` or an `event`, sent unasked by a node."""

    method: Notice
    params: Mapping[str, Json]


@dataclass(frozen=True)
class Result:
    """The result of the request with the same `id`."""

    id: int | str
    result: Mapping[str, Json]


@dataclass(frozen=True)
class Error:
    """An error; `id` is `None` only when a parse error hid the request id."""

    id: int | str | None
    code: int
    message: str
    data: Mapping[str, Json] | None = None

    @property
    def refusal(self) -> Refusal | None:
        """The refusal, if this is error -32000."""
        return Refusal(self.data) if self.code == REFUSED and self.data is not None else None


Message: TypeAlias = Request | Notification | Result | Error


def refused(id: int | str, refusal: Refusal) -> Error:
    """Build the error that carries a refusal."""
    return Error(id, REFUSED, "refused", refusal.data)


def encode(message: Message) -> bytes:
    """Serialise a message as the compact JSON bytes of one line."""
    body: dict[str, Json] = {"jsonrpc": "2.0"}
    if isinstance(message, Request):
        body |= {"id": message.id, "method": message.method, "params": message.params}
    elif isinstance(message, Notification):
        body |= {"method": message.method, "params": message.params}
    elif isinstance(message, Result):
        body |= {"id": message.id, "result": message.result}
    else:
        error: dict[str, Json] = {"code": message.code, "message": message.message}
        if message.data is not None:
            error["data"] = message.data
        body |= {"id": message.id, "error": error}
    return wire_json(body).encode()


def decode(body: bytes) -> Message:
    """Parse one message, refusing repeated names, batches and unknown shapes."""
    try:
        parsed: Any = json.loads(
            body,
            object_pairs_hook=_object,
            parse_constant=_no_constant,
            parse_float=_finite_float,
            parse_int=_double_int,
        )
    except _RepeatedName as error:
        raise MessageError(INVALID_PARAMS, str(error)) from None
    except (ValueError, RecursionError) as error:
        # RecursionError: a body nested deeper than the parser's stack is malformed too.
        raise MessageError(PARSE_ERROR, str(error)) from None
    if not isinstance(parsed, dict):
        raise MessageError(INVALID_REQUEST, "a message is one JSON object")
    message = cast(dict[str, Any], parsed)
    names = set(message)
    if message.get("jsonrpc") != "2.0":
        raise MessageError(INVALID_REQUEST, "jsonrpc is not 2.0")
    if names == {"jsonrpc", "id", "method", "params"} and _is_id(message["id"]):
        return Request(message["id"], _known(message["method"], METHODS), _params(message))
    if names == {"jsonrpc", "method", "params"}:
        return Notification(_known(message["method"], NOTICES), _params(message))
    result = message.get("result")
    if names == {"jsonrpc", "id", "result"} and _is_id(message["id"]) and isinstance(result, dict):
        return Result(message["id"], cast(dict[str, Json], result))
    if names == {"jsonrpc", "id", "error"} and (message["id"] is None or _is_id(message["id"])):
        return _error(message["id"], message["error"])
    raise MessageError(INVALID_REQUEST, "not a request, notification, result or error")


class _RepeatedName(ValueError):
    pass


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    members = dict(pairs)
    if len(members) != len(pairs):
        raise _RepeatedName("an object repeats a name")
    return members


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{text[:20]} is beyond a double")
    return value


def _double_int(text: str) -> int:
    value = int(text)
    try:
        float(value)
    except OverflowError:
        raise ValueError(f"{text[:20]} is beyond a double") from None
    return value


def _is_id(value: object) -> bool:
    return isinstance(value, int | str) and not isinstance(value, bool)


_T = TypeVar("_T", bound=str)


def _known(method: object, known: tuple[_T, ...]) -> _T:
    if method not in known:
        raise MessageError(METHOD_NOT_FOUND, f"unknown method: {method!r}")
    return cast(_T, method)


def _params(message: dict[str, Any]) -> dict[str, Json]:
    params = message["params"]
    if not isinstance(params, dict):
        raise MessageError(INVALID_PARAMS, "params is not an object")
    return cast(dict[str, Json], params)


def _error(id: int | str | None, error: object) -> Error:
    if isinstance(error, dict):
        members = cast(dict[str, Any], error)
        code, text, data = members.get("code"), members.get("message"), members.get("data")
        shaped = set(members) <= {"code", "message", "data"} and isinstance(data, dict | None)
        if (
            shaped
            and isinstance(code, int)
            and not isinstance(code, bool)
            and isinstance(text, str)
        ):
            if code == REFUSED and data is not None:
                try:
                    Refusal(cast(dict[str, Json], data))  # a refusal must be whole to be read
                except ValueError as problem:
                    raise MessageError(INVALID_REQUEST, str(problem)) from None
            return Error(id, code, text, cast("dict[str, Json] | None", data))
    raise MessageError(INVALID_REQUEST, "an error carries a code and a message")
