"""Bookcase discovery survives a serial device that answers the probe with over-deep JSON."""

import pytest

from neuromast.bookcase.links import Links
from neuromast.gateway.driver_host import DriverHost

from .rig import Wall


class Hostile:
    """An unpaired terminal on an owner glob that answers any request with one body."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.asked = False
        self.closed = False

    def write(self, data: bytes) -> None:
        self.asked = True

    def read(self) -> bytes:
        if not self.asked:
            return b""
        self.asked = False
        return b"0\t-\t" + self.body + b"\n"

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    "body",
    [b"[" * 200_000 + b"]" * 200_000, b'{"a":' * 10_000 + b"1" + b"}" * 10_000],
    ids=["array", "object"],
)
def test_a_deeply_nested_probe_reply_is_skipped_and_its_port_closed(body: bytes) -> None:
    ports: list[Hostile] = []

    def open_port(path: str) -> Hostile:
        ports.append(Hostile(body))
        return ports[-1]

    wall = Wall(0)
    links = Links(
        DriverHost(wall), {}, lambda thing: b"k" * 32, lambda: ["/dev/ttyACM9"], open_port
    )
    links.descriptions = {"urn:nm:thing:0000000000000001": {}}
    links.refresh(lambda thing: None)
    assert [port.closed for port in ports] == [True]
    assert links.connected == {}
