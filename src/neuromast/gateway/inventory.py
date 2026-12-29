"""Read-only site inventory and the build's additions to the draft result schemas."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from importlib.resources import files
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from .driver_host import Link
    from .records import Fact

LINK_CAUSE = "The device link was lost."
LINK_NEXT = "Reconnect the same device and wait for a newer sample."
LINK_LOST = f"{LINK_CAUSE} {LINK_NEXT}"

# The registry's device reasons have no camera codes, so a camera worker reports each
# capture condition with the nearest registry code. The served state names the condition,
# and the cause says which code carried it, so the code never stands alone.
CAMERA_STATES = {
    "open_circuit": (
        "absent",
        "No capture source is attached to the camera worker (device code open_circuit).",
        "Check that the camera is plugged in and on its installed route, then read again.",
    ),
    "warming_up": (
        "busy",
        "Another client is using the capture source. The registry has no busy code, "
        "so the device reports warming_up; nothing is warming up.",
        "Wait for the other client to finish, then read again. Ask the owner if it stays busy.",
    ),
    "fault": (
        "permission_denied",
        "The camera worker was denied access to the capture source (device code fault).",
        "Ask the owner to check the worker's camera permissions.",
    ),
    "no_response": (
        "no_frame",
        "The camera link is up, but its capture source supplied no frame. The device code "
        "no_response is the one a lost link also uses; this link is not lost.",
        "Check the camera's stream, then read again.",
    ),
}
STALE_CAUSE = (
    "The camera link is up, but its newest frame is older than the capture's time to live."
)
STALE_NEXT = "Wait for a newer frame; if none arrives, check the camera's stream."
ROUTE_NEXT = (
    "Keep binding to the camera by its id, not its route, and check that each evidence "
    "origin.thing is that id."
)


def unavailable(status: str, reason: str, cause: str, next_action: str) -> dict[str, str]:
    return {"state": status, "reason": reason, "cause": cause, "next": next_action}


def absent(cause: str = "No installed node declares a capture input.") -> dict[str, str]:
    return unavailable("absent", "no_response", cause, "Check the owner's camera installation.")


def camera_state(fact: Fact | None) -> dict[str, str]:
    if fact is not None and fact["state"] == "fresh":
        return {"state": "ready"}
    if fact is not None and fact.get("detail") == LINK_LOST:
        return unavailable("unknown", "no_response", LINK_CAUSE, LINK_NEXT)
    if fact is not None and fact["state"] == "stale":
        # The device reported no reason: the gateway aged the frame out itself.
        return {"state": "no_frame", "cause": STALE_CAUSE, "next": STALE_NEXT}
    return capture_diagnostic(fact.get("why", "no_response") if fact else "no_response")


def capture_diagnostic(why: str) -> dict[str, str]:
    diagnostic = CAMERA_STATES.get(why)
    if diagnostic is not None:
        return unavailable(diagnostic[0], why, diagnostic[1], diagnostic[2])
    return unavailable(
        "unknown", why, "The installed capture could not be read.", "Check the worker and retry."
    )


def capture_detail(why: str) -> str | None:
    """Words for a capture fact whose registry reason alone would be ambiguous."""
    diagnostic = CAMERA_STATES.get(why)
    if diagnostic is None:
        return None
    return f"Camera state {diagnostic[0]}. {diagnostic[1]} {diagnostic[2]}"


def served_route(description: Mapping[str, Any]) -> str:
    """The installed route a client may see, without credentials, queries or fragments."""
    identity = str(description["id"])
    route = str(description.get("base", identity))
    parsed = urlsplit(route)
    if parsed.username is not None or parsed.query or parsed.fragment:
        return identity
    return route


def _named(link: Link) -> str:
    return f"{link.description['title']} ({link.description['id']})"


def route_conflict(link: Link, links: Sequence[Link]) -> dict[str, Any] | None:
    """Another identity advertising this camera's route, or the route installed for it."""
    current = served_route(link.description)
    mine = {current, *([link.installed_route] if link.installed_route else [])}
    causes: list[str] = []
    others: list[str] = []
    shared = current
    for other in links:
        if other is link or other.description["id"] == link.description["id"]:
            continue
        theirs = served_route(other.description)
        installed = other.installed_route
        if theirs in mine:
            shared = theirs
            causes.append(
                f"{_named(other)} also advertises {theirs}."
                if theirs == current
                else f"{_named(other)} now advertises {theirs}, the route installed for this "
                f"camera, which now advertises {current}."
            )
        elif current == installed:
            causes.append(
                f"This camera advertises {current}, the route installed for {_named(other)}."
            )
        else:
            continue
        others.append(str(other.description["id"]))
    if not others:
        return None
    return {"route": shared, "with": others, "cause": " ".join(causes), "next": ROUTE_NEXT}


def inventory(links: Sequence[Link], latest: Callable[[str], Fact | None]) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    cameras = [
        link
        for link in links
        if any(
            prop.get("nm:type") == "capture"
            for prop in link.description.get("properties", {}).values()
        )
    ]
    for link in cameras:
        description = link.description
        identity = str(description["id"])
        props: Mapping[str, Any] = description.get("properties", {})
        lost = unavailable("unknown", "no_response", LINK_CAUSE, LINK_NEXT)
        captures = [
            {
                "ref": ref,
                **(
                    lost
                    if link.lost or link.loss_pending
                    else camera_state(latest(f"{identity}/{ref}"))
                ),
            }
            for ref, prop in props.items()
            if prop.get("nm:type") == "capture"
        ]
        node: dict[str, Any] = {
            "id": identity,
            "title": description["title"],
            "simulated": link.simulated,
            "route": served_route(description),
            "captures": captures,
        }
        conflict = route_conflict(link, cameras)
        if conflict is not None:
            node["route_conflict"] = conflict
        nodes.append(node)
    return {"state": "present", "nodes": nodes} if nodes else {**absent(), "nodes": []}


def attention_lines(cameras: Mapping[str, Any]) -> list[str]:
    """What changed on the camera inventory, as next steps for the site card."""
    lines: list[str] = []
    named: set[str] = set()  # One line per conflicting route; both nodes still carry it.
    for node in cameras.get("nodes", ()):
        name = f"{node['title']} ({node['id']})"
        conflict = node.get("route_conflict")
        if conflict is not None and conflict["route"] not in named:
            named.add(conflict["route"])
            lines.append(f"{name}: route conflict. {conflict['cause']} {conflict['next']}")
        for capture in node["captures"]:
            if capture["state"] != "ready":
                lines.append(
                    f"{name} {capture['ref']} is {capture['state']}: "
                    f"{capture['cause']} {capture['next']}"
                )
    return lines


def add_recipe(card: dict[str, Any], *, listing: bool, identity: object) -> None:
    """Load only the bundled catalogue. A caller-supplied ID is never a path."""
    catalogue = json.loads(files("neuromast").joinpath("recipes.json").read_bytes())
    if listing:
        card["recipes"] = catalogue["recipes"]
    elif isinstance(identity, str) and identity in catalogue["details"]:
        card["recipe"] = catalogue["details"][identity]
    else:
        note = "No such packaged recipe. Read nm_describe with what=recipes and use a listed ID."
        card["next"] = note if card["next"] == "none" else f"{card['next']} {note}"


def extend_result_schema(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    """Add runtime result fields while the authored draft and its vectors stay frozen."""
    fields = schema.get("properties", {})
    if name == "fact.schema.json":
        fields["detail"] = {
            "type": "string",
            "description": (
                "Cause and next action in words, for a lost link or a camera capture "
                "condition whose registry reason code alone would be ambiguous."
            ),
        }
        fields["last_valid"]["properties"]["age_ms"] = {
            "type": "integer",
            "minimum": 0,
            "description": "Age of the last valid observation when the gateway served this read.",
        }
    elif name == "tools/nm_describe.result.json":
        diagnostic: dict[str, Any] = {
            "state": {"type": "string"},
            "reason": {
                "type": "string",
                "description": (
                    "The registry reason code the device reported. The registry has no "
                    "camera codes, so read `state` and `cause` for the camera condition."
                ),
            },
            "cause": {"type": "string"},
            "next": {"type": "string"},
        }
        capture = {
            "type": "object",
            "properties": {"ref": {"type": "string"}, **diagnostic},
            "required": ["ref", "state"],
            "additionalProperties": False,
        }
        node = {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "title": {"type": "string"},
                "simulated": {"type": "boolean"},
                "route": {"type": "string", "description": "The installed device route."},
                "captures": {"type": "array", "items": capture, "minItems": 1},
                "route_conflict": {
                    "type": "object",
                    "description": (
                        "Another identity advertises this node's route, or the route "
                        "installed for it. Bind by `id`, never by route."
                    ),
                    "properties": {
                        "route": {"type": "string"},
                        "with": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "cause": {"type": "string"},
                        "next": {"type": "string"},
                    },
                    "required": ["route", "with", "cause", "next"],
                    "additionalProperties": False,
                },
            },
            "required": ["id", "title", "simulated", "captures"],
            "additionalProperties": False,
        }
        fields["cameras"] = {
            "type": "object",
            "description": (
                "Installed capture nodes by identity, or explicit absence with a cause "
                "and next action."
            ),
            "properties": {**diagnostic, "nodes": {"type": "array", "items": node}},
            "required": ["state", "nodes"],
            "additionalProperties": False,
        }
    return schema
