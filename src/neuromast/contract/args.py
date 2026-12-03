"""Typed arguments of a `write` and their canonical form."""

from collections.abc import Mapping
from typing import TypeAlias, cast

ArgValue: TypeAlias = int | bool | str
Args: TypeAlias = Mapping[str, ArgValue]

MAX_ARGS = 8
_INT32 = range(-(1 << 31), 1 << 31)
_LOWER = "abcdefghijklmnopqrstuvwxyz"
_DIGITS = "0123456789"
_NAME_REST = frozenset(_LOWER + _DIGITS + "_")
_TOKEN = frozenset(_LOWER + _LOWER.upper() + _DIGITS + "_.:-")


class ArgsError(ValueError):
    """Arguments outside the contract's flat, typed form."""


def is_token(value: object, longest: int = 48) -> bool:
    """Tell whether `value` matches `^[A-Za-z0-9_.:-]{1,48}$`."""
    return isinstance(value, str) and 1 <= len(value) <= longest and _TOKEN.issuperset(value)


def is_name(value: object, longest: int = 24) -> bool:
    """Tell whether `value` matches `^[a-z][a-z0-9_]{0,23}$`."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= longest
        and value[0] in _LOWER
        and _NAME_REST.issuperset(value)
    )


def check_args(args: object) -> dict[str, ArgValue]:
    """Return `args` as typed arguments, or raise `ArgsError`."""
    if not isinstance(args, Mapping):
        raise ArgsError("args is not an object")
    members = cast(Mapping[object, object], args)
    if len(members) > MAX_ARGS:
        raise ArgsError("args has more than 8 members")
    checked: dict[str, ArgValue] = {}
    for name, value in members.items():
        if not is_name(name):
            raise ArgsError(f"bad argument name: {name!r}")
        if isinstance(value, bool) or (isinstance(value, int) and value in _INT32):
            checked[cast(str, name)] = value
        elif is_token(value):
            checked[cast(str, name)] = cast(str, value)
        else:
            raise ArgsError(f"bad value for {name}")
    return checked


def canonical_args(args: Args) -> str:
    """Sort names by byte value and write `name=i:<decimal>`, `name=b:1|0` or `name=s:<token>`."""
    return "&".join(_member(name, args[name]) for name in sorted(args))


def _member(name: str, value: ArgValue) -> str:
    if isinstance(value, bool):
        return f"{name}=b:{int(value)}"
    if isinstance(value, int):
        return f"{name}=i:{value}"
    return f"{name}=s:{value}"
