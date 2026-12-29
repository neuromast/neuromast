"""Signed webhook delivery of `nm.note` under the MCP Events extension (Standard Webhooks v1).

A 2xx means the receiver accepted the delivery, and is journalled as `acknowledged`. It never
shows that a model run saw the note: that is the ledger's separate `run` fact.
"""

import base64
import binascii
import contextlib
import hashlib
import hmac
import http.client
import ipaddress
import re
import secrets
import socket
import ssl
import sys
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import anyio
import anyio.to_thread

from neuromast.contract.canonical import Json, wire_json

from .seam import Delivery, Gateway, GatewayError, JsonObject, NoteKind

Post = Callable[[str, bytes, Mapping[str, str]], Awaitable[int]]
"""Send one POST and return the HTTP status; raise `NO_RESPONSE` when no valid reply came back."""

Sleep = Callable[[float], Awaitable[None]]
Clock = Callable[[], int]
"""Milliseconds since the Unix epoch."""

EVENT = "nm.note"
RETRY_DELAYS_S = (0.0, 30.0, 120.0, 600.0)
"""Four attempts within 12.5 minutes: the extension asks for 3 to 5 over at most 10 to 15."""
FINAL_STATUSES = (410, 413)
POST_DEADLINE_S = 5.0
"""The whole of one delivery attempt, from connecting to the status line, in seconds."""
NO_RESPONSE = (OSError, http.client.HTTPException, UnicodeError)
"""What a POST raises without a valid reply: no connection, a malformed reply from the receiver,
or a host name IDNA cannot encode. Each is a failed attempt with status 0."""
_SECRET = re.compile(r"^whsec_([A-Za-z0-9+/]+={0,2})$")


def secret_key(secret: str) -> bytes | None:
    """The HMAC key in a `whsec_` secret, or None unless it decodes to 24 to 64 bytes."""
    match = _SECRET.match(secret)
    if match is None:
        return None
    try:
        key = base64.b64decode(match.group(1), validate=True)
    except binascii.Error:
        return None
    return key if 24 <= len(key) <= 64 else None


def sign(key: bytes, delivery: str, timestamp_s: int, body: bytes) -> str:
    """`v1,` and the base64 HMAC-SHA-256 of `<webhook-id>.<webhook-timestamp>.<body>`."""
    signed = f"{delivery}.{timestamp_s}.".encode() + body
    return "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()


def delivery_id() -> str:
    """A fresh `webhook-id`, random and never derived from the note's id."""
    return "msg_" + secrets.token_urlsafe(18)


def envelope(note: JsonObject) -> dict[str, Json]:
    """The Events occurrence envelope around one note; its cursor is a safe watermark."""
    return {
        "eventId": note["id"],
        "name": EVENT,
        "timestamp": note["at"],
        "data": dict(note),
        "cursor": note["cursor"],
    }


@dataclass
class Subscription:
    """One webhook subscription, keyed by principal, URL, event name and arguments."""

    id: str
    principal: str
    route: str
    url: str
    key: bytes = field(repr=False)
    kinds: frozenset[NoteKind]
    objective: str | None
    cursor: str
    refresh_before_ms: int | None


class Webhooks:
    """Delivers each subscription's notes in order, one message per note, with bounded retries."""

    def __init__(self, gateway: Gateway, post: Post, clock: Clock, sleep: Sleep = anyio.sleep):
        self.gateway = gateway
        self.post = post
        self.clock = clock
        self.sleep = sleep
        self.subscriptions: dict[tuple[str, str, str], Subscription] = {}
        """Keyed by principal, URL and canonical arguments, as the extension's idempotency key."""

    def live(self, sub: Subscription) -> bool:
        """Whether the subscription is still held and its TTL has not run out."""
        expired = sub.refresh_before_ms is not None and self.clock() >= sub.refresh_before_ms
        return not expired and any(held is sub for held in self.subscriptions.values())

    async def deliver(self, sub: Subscription, note: JsonObject) -> Delivery:
        """POST one note until a 2xx, a final status or the last attempt; journal each attempt."""
        body = wire_json(envelope(note)).encode()
        message = delivery_id()
        note_id = str(note["id"])
        for attempt, delay_s in enumerate(RETRY_DELAYS_S, start=1):
            await self.sleep(delay_s)
            if not self.live(sub):
                break
            if await self.gateway.webhook_route(sub.principal, sub.url) != sub.route:
                break
            if not await self.gateway.deliverable(sub.principal, note_id, sub.route):
                break
            timestamp_s = self.clock() // 1000
            headers = {
                "content-type": "application/json",
                "webhook-id": message,
                "webhook-timestamp": str(timestamp_s),
                "webhook-signature": sign(sub.key, message, timestamp_s, body),
                "x-mcp-subscription-id": sub.id,
            }
            try:
                status = await self.post(sub.url, body, headers)
            except NO_RESPONSE:
                status = 0
            outcome: Delivery = "acknowledged" if 200 <= status < 300 else "failed"
            await self.gateway.record_delivery(
                sub.principal, note_id, message, sub.route, outcome, attempt
            )
            if outcome == "acknowledged":
                return outcome
            if status in FINAL_STATUSES:
                break
        await self.gateway.record_delivery(
            sub.principal, note_id, message, sub.route, "abandoned", len(RETRY_DELAYS_S)
        )
        return "abandoned"

    async def run_once(self) -> int:
        """Deliver what is pending on every live subscription; return how many notes went out.

        A subscription's cursor moves past a note only once it is acknowledged or abandoned.
        """
        sent = 0
        now_ms = self.clock()
        for key, sub in list(self.subscriptions.items()):
            expired = sub.refresh_before_ms is not None and now_ms >= sub.refresh_before_ms
            if expired or await self.gateway.webhook_route(sub.principal, sub.url) != sub.route:
                del self.subscriptions[key]
                continue
            page = await self.gateway.notes(
                sub.principal, sub.cursor, sub.kinds, sub.objective, 50, None
            )
            for note in page.notes:
                if not self.live(sub):  # unsubscribed or expired while this page went out
                    break
                await self.deliver(sub, note)
                sub.cursor = str(note["cursor"])
                sent += 1
            else:
                sub.cursor = page.cursor
        return sent

    async def run(self, every_s: float = 5.0) -> None:
        """Deliver forever, every `every_s` seconds."""
        while True:
            try:
                await self.run_once()
            except (GatewayError, OSError):
                print(
                    "neuromast: webhook delivery could not reach the gateway; retrying.",
                    file=sys.stderr,
                )
            await self.sleep(every_s)


def deliverable_address(host: str, port: int) -> str:
    """A resolved address for `host` that is not loopback, link-local, multicast or reserved.

    The URL is an owner-registered route, so a LAN receiver is allowed; the loopback interface,
    where the console and the authority service listen, never is.
    """
    for *_, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        address = ipaddress.ip_address(sockaddr[0])
        blocked = address.is_loopback or address.is_link_local or address.is_multicast
        if not (blocked or address.is_reserved or address.is_unspecified):
            return str(address)
    raise OSError(f"{host} has no deliverable address")


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to an address checked beforehand, verifying the certificate for the host name.

    `abandon` shuts the socket from another thread, so a blocked read or handshake ends now.
    """

    def __init__(self, host: str, port: int, address: str, timeout_s: float) -> None:
        super().__init__(host, port, timeout=timeout_s)
        self._address = address
        self._tls = ssl.create_default_context()
        self._lock = threading.Lock()
        self._abandoned = False

    def connect(self) -> None:
        raw = socket.create_connection((self._address, self.port), self.timeout)
        tls = self._tls.wrap_socket(raw, server_hostname=self.host, do_handshake_on_connect=False)
        with self._lock:
            self.sock = tls
            if self._abandoned:
                raise OSError("the delivery deadline passed")
        tls.do_handshake()

    def abandon(self) -> None:
        with self._lock:
            self._abandoned = True
            sock = self.sock
        if sock is not None:
            # The plain socket's shutdown: an SSL one would clear state the reader still uses.
            with contextlib.suppress(OSError):
                socket.socket.shutdown(sock, socket.SHUT_RDWR)


def _post_blocking(
    connection: _PinnedHTTPS, url: str, body: bytes, headers: Mapping[str, str]
) -> int:
    parts = urlsplit(url)
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connection.request("POST", path, body=body, headers=dict(headers))
        return connection.getresponse().status  # a redirect is a non-2xx status, never followed
    finally:
        connection.close()


async def https_post(url: str, body: bytes, headers: Mapping[str, str]) -> int:
    """POST over HTTPS within `POST_DEADLINE_S` in all, without following redirects.

    At the deadline, or on cancellation, the socket is shut and the worker thread let go.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise OSError("a webhook URL must be https")
    host, port = parts.hostname, parts.port or 443
    connection: _PinnedHTTPS | None = None
    try:
        with anyio.fail_after(POST_DEADLINE_S):
            address = await anyio.to_thread.run_sync(
                deliverable_address, host, port, abandon_on_cancel=True
            )
            connection = _PinnedHTTPS(host, port, address, POST_DEADLINE_S)
            return await anyio.to_thread.run_sync(
                _post_blocking, connection, url, body, headers, abandon_on_cancel=True
            )
    except TimeoutError:
        raise OSError("the receiver did not answer within the delivery deadline") from None
    finally:
        if connection is not None:
            connection.abandon()
