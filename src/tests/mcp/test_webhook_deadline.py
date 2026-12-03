"""One webhook POST has one total deadline, and cancelling it waits for no stuck thread.

A loopback receiver that accepts and never answers holds every socket read; the per-read
timeout (5 s) never fires within the test. Real time spent: well under a second.
"""

import socket
import threading
import time
from collections.abc import Iterator

import anyio
import pytest

from neuromast.mcp import webhook

pytestmark = pytest.mark.anyio
HEADERS: dict[str, str] = {}


class Silent:
    """A loopback listener that accepts one connection and never writes to it."""

    def __init__(self) -> None:
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.accepted = threading.Event()
        self.closed = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        conn, _ = self.listener.accept()
        self.accepted.set()
        with conn:
            conn.settimeout(5)
            try:
                while conn.recv(4096):  # the client's hello, then its end
                    pass
            except OSError:
                pass
            self.closed.set()


def loopback(host: str, port: int) -> str:
    return "127.0.0.1"  # for this test only: a webhook never goes to loopback


@pytest.fixture
def silent(monkeypatch: pytest.MonkeyPatch) -> Iterator[Silent]:
    monkeypatch.setattr(webhook, "deliverable_address", loopback)
    monkeypatch.setattr(webhook, "POST_DEADLINE_S", 0.2)
    receiver = Silent()
    yield receiver
    receiver.listener.close()


async def test_a_silent_receiver_is_no_response_at_the_total_deadline(silent: Silent) -> None:
    started = time.monotonic()
    with anyio.fail_after(2), pytest.raises(OSError):
        await webhook.https_post(f"https://hooks.example:{silent.port}/", b"{}", HEADERS)
    assert time.monotonic() - started < 1.5
    assert await anyio.to_thread.run_sync(silent.closed.wait, 2)  # the socket was let go


async def test_cancelling_a_delivery_waits_for_no_stuck_thread(
    silent: Silent, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webhook, "POST_DEADLINE_S", 3.0)  # a cancel, not the deadline, ends it
    started = time.monotonic()
    with anyio.fail_after(2):
        async with anyio.create_task_group() as tasks:
            url = f"https://hooks.example:{silent.port}/"
            tasks.start_soon(webhook.https_post, url, b"{}", HEADERS)
            await anyio.to_thread.run_sync(silent.accepted.wait, 2)
            tasks.cancel_scope.cancel()
    assert time.monotonic() - started < 0.7
    assert await anyio.to_thread.run_sync(silent.closed.wait, 2)
