"""Owner-registered routes and their public descriptions."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .records import errors


def check_route(record: Mapping[str, Any]) -> dict[str, Any]:
    """Check the public route fields and private delivery settings."""
    route = dict(record)
    credential = route.pop("credential", None)
    if "webhook_url" in route:
        url = route.pop("webhook_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError("invalid webhook URL")
        endpoint = urlsplit(url)
        if (
            route.get("delivery") != "webhook"
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.port == 0
            or "#" in url
            or any(char.isspace() for char in url)
        ):
            raise ValueError("invalid webhook URL")
    card = {"site": "local", "journal_rev": 0, "routes": [route]}
    if (
        errors(card, "tools/nm_describe.result.json")
        or not route.get("quota_account")
        or (credential is not None and (not isinstance(credential, str) or not credential))
    ):
        raise ValueError("invalid wake route")
    return dict(record)


def public_route(record: dict[str, Any]) -> dict[str, Any]:
    """Return the route details without private delivery settings."""
    return {
        name: value for name, value in record.items() if name not in ("credential", "webhook_url")
    }
