"""A refusal a peer sends must be whole to be read; malformed lines never end the gateway's loop."""

import subprocess
import sys
from collections.abc import Mapping
from typing import Any

import pytest

from neuromast.contract.canonical import wire_json
from neuromast.contract.messages import Error, MessageError, Notification, Result, decode, encode
from neuromast.gateway.driver_host import DriverHost, StdioPort, StdioSession

DEEP = b"[" * 20000 + b"]" * 20000


def _refused(data: Any) -> bytes:
    error: dict[str, Any] = {"code": -32000, "message": "refused", "data": data}
    return wire_json({"jsonrpc": "2.0", "id": 1, "error": error}).encode()


@pytest.mark.parametrize(
    "data",
    [
        {"reason": "bogus", "retry": "never", "enforcer": "device"},
        {"reason": "busy", "retry": "soon", "enforcer": "device"},
        {"reason": "busy", "enforcer": "device"},
        {"retry": "never", "enforcer": "device"},
        {"reason": "busy", "retry": "later"},
        {"reason": "busy", "retry": "later", "enforcer": 7},
        {"reason": "out_of_range", "retry": "never", "enforcer": "device", "field": "for_ms"},
        {},
    ],
)
def test_a_refusal_without_a_known_reason_retry_and_enforcer_is_not_a_message(
    data: Mapping[str, object],
) -> None:
    with pytest.raises(MessageError) as raised:
        decode(_refused(data))
    assert raised.value.code == -32600


def test_a_whole_refusal_and_other_errors_still_decode() -> None:
    data = {"reason": "busy", "field": "ref", "retry": "later", "enforcer": "device"}
    error = decode(_refused(data))
    assert isinstance(error, Error) and error.refusal is not None
    assert (error.refusal.reason, error.refusal.retry) == ("busy", "later")
    bare = decode(b'{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"refused"}}')
    assert isinstance(bare, Error) and bare.refusal is None
    other = decode(_refused({"anything": 1}).replace(b"-32000", b"-32602"))
    assert isinstance(other, Error) and other.refusal is None


class Scripted:
    """A `stdio` service's pipes that answer every request and send queued lines unasked."""

    def __init__(self) -> None:
        self.queued = b""

    def write(self, data: bytes) -> None:
        request = decode(data.rstrip(b"\n"))
        assert not isinstance(request, Error | Result | Notification)
        result: dict[str, Any] = {
            "boot": "t1",
            "tick": 5000,
            "rev": 0,
            "latched": [],
            "inhibited": [],
        }
        self.queued += encode(Result(request.id, result)) + b"\n"

    def read(self) -> bytes:
        out, self.queued = self.queued, b""
        return out


def test_a_deeply_nested_line_does_not_end_driver_host_poll() -> None:
    port = Scripted()
    host = DriverHost(lambda: 1000)
    host.attach({"id": "urn:nm:thing:svc", "title": "svc"}, StdioSession(port), simulated=True)
    report = Notification("report", {"boot": "t1", "seq": 1, "tick": 5100, "pack": []})
    port.queued = DEEP + b"\n" + encode(report) + b"\n"
    assert host.poll() == [("urn:nm:thing:svc", report)]


def test_a_deeply_nested_line_from_a_child_does_not_end_its_call() -> None:
    script = (
        "import sys; line = sys.stdin.readline(); "
        f"sys.stdout.write('[' * {len(DEEP) // 2} + ']' * {len(DEEP) // 2} + '\\n'); "
        'sys.stdout.write(\'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\\n\'); '
        "sys.stdout.flush(); sys.stdin.readline()"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        reply = StdioSession(StdioPort(child, reply_s=10.0)).call("health", {})
        assert reply == Result(1, {"ok": True})
    finally:
        child.kill()
        child.wait()
        assert child.stdin is not None and child.stdout is not None
        child.stdin.close()
        child.stdout.close()
