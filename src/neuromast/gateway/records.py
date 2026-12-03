"""The records the gateway keeps, typed after their schemas, with validation and digests."""

from collections.abc import Iterator, Mapping
from functools import cache
from importlib.resources import files
from typing import Any, Literal, NotRequired, TypeAlias, TypedDict, cast, get_args

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from ..contract.canonical import Json, canonical_json, digest
from ..data import read_json
from .inventory import extend_result_schema

Scope: TypeAlias = Literal["observe", "evidence", "watch", "act", "stop", "setup", "build"]
Kind: TypeAlias = Literal["measured", "computed", "inferred"]
FactState: TypeAlias = Literal["fresh", "stale", "blind", "unknown"]
Attest: TypeAlias = Literal["none", "vouched", "signed", "attested"]
Level: TypeAlias = Literal["read", "summary", "wake"]
Evidence: TypeAlias = Literal["none", "summary", "crop"]
NoteKind: TypeAlias = Literal["wake", "summary", "blind", "approval_needed", "synthetic"]
Origin: TypeAlias = Literal["sensor", "schedule", "owner", "system"]
Liveness: TypeAlias = Literal["transport", "host_asserted", "observed"]

EVIDENCE_ORDER: tuple[Evidence, ...] = get_args(Evidence)
BASE = "https://neuromast.example/schemas/v0.5/"
_OUTSIDE_DIGEST = ("revision", "digest", "state", "approval", "tuned")


class LastValid(TypedDict):
    """The last fresh value of a fact that is now unknown."""

    value: Any
    observed: str
    age_ms: NotRequired[int]


class Fact(TypedDict):
    """One row of the world state (`fact.schema.json`)."""

    subject: str
    fact: str
    value: Any
    kind: Kind
    state: FactState
    observed: str
    produced: str
    producer: str
    journal_rev: int
    unit: NotRequired[str]
    valid_until: NotRequired[str]
    inputs: NotRequired[list[str]]
    cal: NotRequired[str]
    attest: NotRequired[Attest]
    why: NotRequired[str]
    detail: NotRequired[str]
    last_valid: NotRequired[LastValid]
    world_text: NotRequired[bool]
    simulated: NotRequired[bool]


class NoteFact(TypedDict):
    """A fact as a note carries it."""

    subject: str
    fact: str
    value: Any
    state: FactState
    unit: NotRequired[str]
    world_text: NotRequired[bool]


class Counts(TypedDict):
    """Firings a note stands for."""

    fired: int
    suppressed: int
    collapsed: int


class Note(TypedDict):
    """`nm.note`, the one event type: it names no operation and grants nothing."""

    id: str
    kind: NoteKind
    origin: Origin
    at: str
    journal_rev: int
    cursor: str
    objective: NotRequired[str]
    rule: NotRequired[str]
    subject: NotRequired[str]
    facts: NotRequired[list[NoteFact]]
    counts: NotRequired[Counts]
    console: NotRequired[str]


# The functional form, because `from` is a keyword: the window an owner armed (SP-24).
Armed = TypedDict(
    "Armed",
    {
        "approval": str,
        "from": str,
        "until": str,
        "max_starts": int,
        "max_total": dict[str, int],
        "idle_close_s": int,
        "repeat": NotRequired[Literal["none", "daily"]],
        "through": NotRequired[str],
    },
)


class Effect(TypedDict):
    """One output a principal may ask for."""

    target: str
    budget_key: str
    class_max: Literal["benign", "damaging", "injurious"]
    holds: bool
    max_starts_per_day: int
    max_total: dict[str, int]
    armed: NotRequired[Armed]


class CameraGrant(TypedDict):
    """Limits on which camera inference and crop a principal may receive."""

    regions: list[str]
    classes: list[str]
    retention_s: int
    indicator: Literal[True]


class Attention(TypedDict):
    """The attention block: what a principal may watch and how often it may be told."""

    inputs: list[str]
    wakes_per_hour: int
    wakes_per_day: int
    min_hold_ms: int
    min_cooldown_ms: int
    summary_window_s: int
    routes: list[str]
    evidence_policy_max: Evidence
    reserved_per_day: int
    blind_after_s: int
    max_rules: int
    max_expiry_s: int
    self_arm: Literal["none", "measured_only"]
    min_blanking_ms: NotRequired[int]
    evidence_max_bytes: NotRequired[int]
    status_every_s: NotRequired[int]
    camera: NotRequired[CameraGrant]


class Grant(TypedDict):
    """The owner-held limits for one principal (`grant.schema.json`)."""

    id: str
    revision: int
    digest: str
    principal: str
    route: str
    liveness: Liveness
    purchase_isolated: bool
    scopes: list[Scope]
    subjects: list[str]
    purpose: str
    attention: Attention
    effects: list[Effect]
    expires: str
    revoked: NotRequired[str]


class Input(TypedDict):
    """A rule's typed input, bound to its producer."""

    id: str
    ref: str
    kind: Kind
    producer: str
    max_age_ms: int
    cal: NotRequired[str]
    attest: NotRequired[Attest]


class Tell(TypedDict):
    """A notification rule's effect."""

    level: Level
    evidence: Evidence
    route: NotRequired[str]


class Then(TypedDict):
    """An acting rule's effect: one bounded write."""

    target: str
    max_starts_per_day: int
    max_total: dict[str, int]
    args: NotRequired[dict[str, int | bool | str]]
    routine: NotRequired[str]


class RuleEffect(TypedDict, total=False):
    """Exactly one of `tell` or `then`."""

    tell: Tell
    then: Then


class Rule(TypedDict):
    """A notification or acting rule (`rule.schema.json`). `condition` is the closed grammar."""

    id: str
    revision: int
    digest: str
    author: str
    label: str
    inputs: list[Input]
    effect: RuleEffect
    expires: str
    state: str
    objective: NotRequired[str]
    condition: NotRequired[dict[str, Any]]
    schedule: NotRequired[dict[str, str]]
    hold_ms: NotRequired[int]
    rearm: NotRequired[dict[str, int]]
    cooldown_ms: NotRequired[int]
    blanking_ms: NotRequired[int]
    tunable: NotRequired[dict[str, dict[str, float]]]
    tuned: NotRequired[dict[str, float]]
    pinned: NotRequired[bool]
    approval: NotRequired[str]


class Maintain(TypedDict):
    """A fact an objective keeps, and the builder that makes it."""

    fact: str
    builder: str
    params: NotRequired[dict[str, Any]]


class Objective(TypedDict):
    """The reason a state is kept and a rule exists (`objective.schema.json`)."""

    id: str
    revision: int
    digest: str
    author: str
    words: str
    subjects: list[str]
    sources: list[str]
    maintain: list[Maintain]
    rules: list[str]
    tell: dict[str, str]
    expires: str
    state: str
    review: NotRequired[str]


def refusal(
    reason: str, retry: str, enforcer: str = "gateway", /, **facts: object
) -> dict[str, Any]:
    """A refusal in the one shape (`refusal.schema.json`), checked so a bad one fails closed."""
    data: dict[str, Any] = {"reason": reason, **facts, "enforcer": enforcer, "retry": retry}
    problems = errors(data, "refusal.schema.json")
    if problems:
        raise ValueError(f"malformed refusal: {problems}")
    return data


def record_digest(record: Mapping[str, object]) -> str:
    """The SHA-256 of a record's RFC 8785 form, without revision, digest, state, approval, tuned."""
    return digest(record_bytes(record))


def record_bytes(record: Mapping[str, object]) -> bytes:
    """The canonical bytes hashed by record_digest."""
    kept = {name: value for name, value in record.items() if name not in _OUTSIDE_DIGEST}
    return canonical_json(cast(Json, kept))


def errors(instance: object, name: str, definition: str = "") -> list[str]:
    """List what is wrong with `instance` under a packaged schema, or one of its `$defs`."""
    ref = BASE + name + ("#/$defs/" + definition if definition else "")
    validator = Draft202012Validator(
        {"$ref": ref}, registry=_registry(), format_checker=FormatChecker()
    )
    # jsonschema's own annotations leave one overload of iter_errors unknown.
    found: Iterator[Any] = cast(Any, validator).iter_errors(instance)
    return [f"{'/'.join(map(str, error.absolute_path)) or '.'}: {error.message}" for error in found]


@cache
def _registry() -> Registry[Any]:
    root = files("neuromast.data").joinpath("schemas")
    names = [item.name for item in root.iterdir() if item.name.endswith(".json")]
    names += ["tools/" + item.name for item in root.joinpath("tools").iterdir()]
    schemas = [extend_result_schema(name, read_json("schemas/" + name)) for name in names]
    resources: list[tuple[str, Resource[Any]]] = [
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas
    ]
    empty: Registry[Any] = Registry()
    return empty.with_resources(resources)
