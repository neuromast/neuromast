"""Bounded TCP streams for the authenticated line session."""

import ipaddress
import select
import socket
import time
from dataclasses import dataclass
from typing import ClassVar, Literal

from ..contract.frame import FrameError, parse_frame
from ..contract.messages import Error, MessageError, Request, Result, decode
from .driver_host import RX
from .local_socket import wait_readable

TIMEOUT_S = 2.0
READ_BATCH = 16 * RX


@dataclass(frozen=True)
class TcpEndpoint:
    """An explicit IP endpoint. The localhost alias requires no DNS lookup."""

    binding: ClassVar[Literal["tcp"]] = "tcp"
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address
    port: int
    allow_non_loopback: bool = False

    def __post_init__(self) -> None:
        if not self.ip.is_loopback and not self.allow_non_loopback:
            raise ValueError("TCP requires loopback unless --allow-non-loopback-tcp is supplied")
        if not 0 < self.port < 65536:
            raise ValueError("TCP port must be in the range 1 to 65535")

    @classmethod
    def parse(cls, address: str, *, allow_non_loopback: bool = False) -> "TcpEndpoint":
        host, colon, port = address.rpartition(":")
        if not colon or not port.isascii() or not port.isdecimal() or len(port) > 5:
            raise ValueError("TCP endpoint must be host:port or [IPv6]:port")
        bracketed = host.startswith("[") and host.endswith("]")
        literal = host[1:-1] if bracketed else host
        if literal == "localhost":
            literal = "127.0.0.1"
        try:
            ip = ipaddress.ip_address(literal)
        except ValueError:
            raise ValueError("TCP host must be an IP literal or localhost") from None
        if bracketed != (ip.version == 6) or "%" in literal:
            raise ValueError("TCP IPv6 addresses must use brackets and have no scope suffix")
        return cls(ip, int(port), allow_non_loopback)

    def open(self) -> "TcpPort":
        return TcpPort(self)


class TcpPort:
    """One socket behind the SerialSession port seam, with a bounded receive buffer."""

    def __init__(self, endpoint: TcpEndpoint, *, reply_s: float = TIMEOUT_S) -> None:
        self.endpoint = endpoint
        self.reply_s = reply_s
        self._connection: socket.socket | None = None
        self._pending = bytearray()
        self._owed: int | str | None = None
        self._deadline = 0.0
        self.reopen()

    def reopen(self) -> "TcpPort":
        """Replace the old socket so SerialSession can negotiate fresh keys and counters."""
        self.close()
        self._pending.clear()
        self._owed = None
        self._deadline = 0.0
        ip = self.endpoint.ip
        family = socket.AF_INET if ip.version == 4 else socket.AF_INET6
        connection = socket.socket(family, socket.SOCK_STREAM)
        try:
            connection.settimeout(self.reply_s)
            connection.connect((str(ip), self.endpoint.port))
            connection.setblocking(False)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return self

    def close(self) -> None:
        """Release the current connection, including after a failed reopen."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _socket(self) -> socket.socket:
        if self._connection is None:
            raise ConnectionError("TCP connection is closed")
        return self._connection

    def write(self, data: bytes) -> None:
        """Send a request once with a bounded write and a single reply deadline."""
        message = decode(parse_frame(data).body)
        if not isinstance(message, Request) or len(data) > RX:
            raise ValueError("TCP port requires one bounded request line")
        connection = self._socket()
        try:
            connection.settimeout(self.reply_s)
            connection.sendall(data)
            connection.setblocking(False)
        except OSError:
            self.close()
            raise
        self._owed = message.id
        self._deadline = time.monotonic() + self.reply_s

    def readline(self, end: float) -> bytes:
        """Read one complete line for the diagnostic discovery exchange."""
        connection = self._socket()
        while True:
            index = self._pending.find(b"\n")
            if index >= 0:
                line = bytes(self._pending[: index + 1])
                del self._pending[: index + 1]
                return line
            remaining = RX - len(self._pending)
            if not remaining:
                self.close()
                raise ConnectionError("TCP peer exceeded the receive limit")
            if not wait_readable(
                lambda wait: bool(select.select([connection], [], [], wait)[0]), end
            ):
                raise TimeoutError("TCP peer did not finish a line")
            chunk = connection.recv(remaining)
            if not chunk:
                self.close()
                raise ConnectionError("TCP peer closed the stream")
            self._pending.extend(chunk)

    def read(self) -> bytes:
        """Read a bounded batch. Only SerialSession decides whether a reply is authentic."""
        batch = bytearray()
        total = 0
        while total < READ_BATCH:
            try:
                line = self.readline(self._deadline if self._owed is not None else 0.0)
            except TimeoutError:
                self._owed = None
                break
            except OSError:
                self.close()
                if batch:
                    break
                raise
            total += len(line)
            try:
                message = decode(parse_frame(line).body)
            except RecursionError:
                # SerialSession's decoder expects malformed frames to be bounded.
                continue
            except (FrameError, MessageError):
                pass  # SerialSession handles ordinary framing and message errors.
            else:
                if isinstance(message, Result | Error) and message.id == self._owed:
                    self._owed = None
            batch.extend(line)
            if self._owed is not None and time.monotonic() >= self._deadline:
                break
        return bytes(batch)
